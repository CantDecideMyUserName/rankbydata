from concurrent.futures import ThreadPoolExecutor

from django.core.management.base import BaseCommand
from django.db import connections

from datakeys import jobs, live


def one(pk):
    try:
        row = jobs.run(pk)
        live.after(row)
        return row
    finally:
        connections.close_all()


class Command(BaseCommand):
    help = "Run questions to the connected SEO tools: one job, or everything that is due."

    def add_arguments(self, parser):
        parser.add_argument("--job", type=int, help="run this job only")

    def handle(self, *args, **opts):
        if opts["job"]:
            live.after(jobs.run(opts["job"]))
            return
        jobs.sweep()
        live.tidy()
        due = [job.pk for row in live.due() if (job := live.plan(row))]
        todo = list(dict.fromkeys([*jobs.waiting(), *due]))
        if len(todo) == 1:
            done = [jobs.run(todo[0])]
            live.after(done[0])
        else:
            with ThreadPoolExecutor(4) as pool:
                done = list(pool.map(one, todo))
        done = [row for row in done if row]
        for row in done:
            self.stdout.write(f"{row.site.domain}: {row.job} {row.state}, {row.done} of {row.total}")
        self.stdout.write(f"{len(done)} jobs")
