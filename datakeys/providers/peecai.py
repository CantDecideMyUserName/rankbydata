from datetime import date, timedelta

from .base import Answer, Field, Terms, Tool, Unit

DAYS = 28
MOST = 1000


def named(row, part):
    return (row.get(part) or {}).get("id") or ""


class PeecAi(Tool):
    slug = "peecai"
    name = "Peec AI"
    website = "https://peec.ai/"
    help_url = "https://app.peec.ai/api-keys"
    base = "https://api.peec.ai/customer/v1"
    brings = "How often AI assistants name your brand, prompt by prompt, against the rivals in the same answers."
    plan = "Pro, Advanced, Enterprise and agency plans. Starter plans have no API access."
    fields = (Field("key", "API key", hint="Made on the API Keys page, under Company in Peec"),
              Field("project", "Project ID", secret=False, pattern=r"or_[0-9a-fA-F-]{36}",
                    hint="Starts with or_, in the address bar of your Peec project"))
    unit = Unit("count", "request", "requests")
    limit = 2000
    # 200 a minute for one project
    gap = 0.3
    engine = "AI assistants"
    most = {"prompts": MOST}
    days = {"prompts": DAYS}
    notes = {"prompts": "The last 28 days, for the prompts you already track in Peec. Peec runs them, this reads them."}
    terms = Terms(source="https://peec.ai/terms", read="2027-01-01", consent=True, drop_with_key=True,
                  note="Section 1.5(c) forbids using the service to build a competing or detrimental product, and 1.3 "
                       "allows internal business use only, so this stays off until Peec agrees to it in writing. "
                       "Nothing in the terms sets a limit on how long a result may be kept.")

    @classmethod
    def cost(cls, job, ask):
        return 0 if job == "balance" else 3

    def headers(self):
        return {"X-API-Key": self.values["key"]}

    def explain(self, reply):
        said = str(reply.data).lower()
        if reply.status == 400 and "project" in said:
            return "account"
        return None

    def balance(self, ask):
        self.call("GET", "/projects", params={"limit": 1})
        return Answer({}, 0)

    def mine(self, project):
        found = self.call("GET", "/brands", params={"project_id": project, "limit": MOST}).data
        return [b["id"] for b in found.get("data") or [] if b.get("is_own")]

    def wording(self, project, most):
        found = self.call("GET", "/prompts", params={"project_id": project, "limit": most}).data
        said = {}
        for row in found.get("data") or []:
            messages = row.get("messages") or []
            said[row["id"]] = messages[0].get("content", "") if messages else ""
        return said

    def prompts(self, ask):
        project, most = self.values["project"], min(ask.limit, MOST)
        mine = self.mine(project)
        if not mine:
            raise self.fail("account")
        end = date.today()
        found = self.call("POST", "/reports/brands", data={
            "project_id": project,
            "start_date": (end - timedelta(days=DAYS - 1)).isoformat(),
            "end_date": end.isoformat(),
            "dimensions": ["prompt_id"],
            "filters": [{"field": "brand_id", "operator": "in", "values": mine}],
            "limit": most,
        }).data
        said = self.wording(project, most)
        rows = [{"prompt": said.get(named(row, "prompt"), ""), "mentions": row.get("mention_count"),
                 "visibility": row.get("visibility"), "position": row.get("position"),
                 "sentiment": row.get("sentiment")}
                for row in found.get("data") or []]
        return Answer({"total": len(rows), "rows": rows})
