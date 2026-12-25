import json
import logging
import queue
import threading
import time

from . import keys, limits, prompt, tools
from .providers import ProviderError

log = logging.getLogger(__name__)
TOO_SLOW = "This took too long. Ask about one thing at a time."
FAILED = "Something went wrong. Try again."


class TimeUp(Exception):
    pass


def line(kind, **values):
    return (json.dumps({"type": kind, **values}, ensure_ascii=False) + "\n").encode()


class Answer:
    def __init__(self, request, site, key, provider, slot, question, history):
        self.request, self.site, self.key, self.provider, self.slot = request, site, key, provider, slot
        self.question, self.history = question, history
        self.deadline = time.monotonic() + limits.SECONDS
        self.status, self.sources = "Reading your question", []
        self.old, self.read = {}, set()
        self.wrote, self.looked, self.broke, self.finished, self.closed = 0, False, False, False, False
        self.stopped = threading.Event()
        self.lines = self._lines()

    def __iter__(self):
        return self

    def __next__(self):
        return next(self.lines)

    # Django calls this on disconnect too
    def close(self):
        if self.closed:
            return
        self.closed = True
        self.stopped.set()
        try:
            self.lines.close()
        finally:
            # no answer, no free question used
            used = self.finished or self.looked or self.wrote >= limits.ANSWER_CHARS
            limits.free_slot(self.slot, refund=self.broke or not used)
            self.provider.close()

    def _lines(self):
        try:
            yield self._say(self.status)
            yield from self._work()
            keys.mark(self.key)
            self.finished = True
            yield line("done", sources=self.sources[:limits.MAX_SOURCES])
        except ProviderError as e:
            self.broke = e.code in limits.OUR_FAULT
            keys.mark(self.key, e)
            yield line("error", code=e.code, message=str(e))
        except TimeUp:
            yield line("error", code="time_limit", message=TOO_SLOW)
        except Exception:
            self.broke = True
            log.exception("Ask failed for %s", self.site.domain)
            yield line("error", code="failed", message=FAILED)

    def _say(self, text):
        self.status = text
        return line("status", text=text)

    def _work(self):
        messages, self.old = prompt.messages(self.request, self.site, self.question, self.history)
        self.provider.begin(prompt.SYSTEM, tools.specs(), messages)
        for n in range(limits.ROUNDS + 1):
            turn = yield from self._listen(self.provider.turn(last=n == limits.ROUNDS))
            if turn.stop != "tools" or n == limits.ROUNDS:
                break
            results, self.looked = [], True
            for i, call in enumerate(turn.calls):
                if i < limits.CALLS_PER_ROUND and call.name in tools.TOOLS:
                    yield self._say(tools.TOOLS[call.name].status)
                results.append((call, *self._lookup(call, i)))
            self.provider.answer(results)
            yield self._say("Writing the answer")
        if not self.wrote or turn.stop == "tools":
            raise self.provider.fail("ai_failed")

    def _lookup(self, call, index):
        self._check_time()
        if index >= limits.CALLS_PER_ROUND:
            return json.dumps({"error": "Too many lookups at once."}), False
        try:
            text, sources, ok = tools.run(self.request, self.site, call.name, call.args)
        except Exception:
            log.exception("Ask tool failed for %s", self.site.domain)
            return json.dumps({"error": "This data could not be read."}), False
        if ok:
            self.read.add(tools.TOOLS[call.name].source)
        self.sources += [s for s in sources if ok and s not in self.sources]
        return text, ok

    def _old_line(self):
        # not left to the model
        said = prompt.old_line({name: day for name, day in self.old.items() if name in self.read})
        return f"{said}\n\n" if said else ""

    def _check_time(self):
        if time.monotonic() > self.deadline:
            raise TimeUp

    def _listen(self, source):
        # own thread: silence must not block
        heard = queue.Queue()

        def read():
            try:
                while not self.stopped.is_set():
                    try:
                        heard.put(("text", next(source)))
                    except StopIteration as e:
                        heard.put(("end", e.value))
                        return
                source.close()
            except BaseException as e:  # noqa: BLE001
                heard.put(("error", e))

        threading.Thread(target=read, name="ask-reader", daemon=True).start()
        held, open_, spoke = "", False, time.monotonic()
        while True:
            self._check_time()
            try:
                kind, value = heard.get(timeout=0.5)
            except queue.Empty:
                if time.monotonic() - spoke >= limits.KEEPALIVE:
                    spoke = time.monotonic()
                    yield line("status", text=self.status)
                continue
            spoke = time.monotonic()
            if kind == "error":
                raise value
            if kind == "text":
                held += value
                if not open_ and len(held) < limits.HOLD_CHARS:
                    continue
            # a note before a lookup is dropped
            if held and (kind == "text" or value.stop != "tools"):
                if not open_ and self.wrote:
                    held = "\n\n" + held.lstrip()
                elif not self.wrote:
                    held = self._old_line() + held.lstrip()
                open_, self.wrote = True, self.wrote + len(held)
                yield line("text", text=held)
                held = ""
            if kind == "end":
                return value
