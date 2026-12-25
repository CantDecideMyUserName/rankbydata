import json
import time

from django.http import JsonResponse, StreamingHttpResponse
from django.urls import include, path

PROVIDERS = [{"id": "lab", "label": "Test Lab", "models": [], "help_url": ""},
             {"id": "own", "label": "Own AI", "models": [{"id": "m1", "label": "M1"}], "help_url": ""}]
state = {}


def reset(**changes):
    state.clear()
    state.update(key=None, asked=[],
                 free={"limit": 9, "used": 0, "left": 9, "provider": "lab", "agreed": False}, **changes)


def fail(code, message, status=409):
    return JsonResponse({"ok": False, "error": {"code": code, "message": message}}, status=status)


def key(request):
    return JsonResponse({"ok": True, "key": state["key"], "providers": PROVIDERS, "free": state["free"]})


def agree(request):
    state["free"]["agreed"] = True
    return JsonResponse({"ok": True})


def change(request):
    state.update(json.loads(request.GET["to"]))
    return JsonResponse({"ok": True, "asked": state["asked"]})


def ask(request, domain):
    body = json.loads(request.body)
    if not state["key"]:
        free = state["free"]
        if not free:
            return fail("no_ai_key", "Add a key.")
        if not free["agreed"]:
            return fail("ai_consent_needed", "Agree first.")
        if not free["left"]:
            return fail("free_used_up", "No free questions left.")
        free["left"] -= 1
    state["asked"].append({"domain": domain, **body})
    return StreamingHttpResponse(answer(body["question"]), content_type="application/x-ndjson")


def answer(question):
    def line(**x):
        return json.dumps(x) + "\n"

    yield line(type="status", text="Reading queries")
    if question == "badkey":
        yield line(type="error", code="bad_key", message="The provider refused this key")
        return
    yield line(type="text", text="Clicks **fell**.\n\n")
    for n in range(200 if question == "slow" else 1):
        yield line(type="text", text=f"part {n} ")
        time.sleep(0.05)
    if question == "cut":
        return
    # split in the middle of a line
    whole = line(type="text", text="\n- one <img src=x onerror=alert(1)>\n- [two](javascript:alert(2))\n\n| Page | Clicks |\n"
                                   "|---|---|\n| /a | 12 |\n")
    yield whole[:20]
    yield whole[20:]
    yield line(type="done", sources=[
        {"label": "Performance", "href": "/mine.example/google/"}, {"label": "Bad", "href": "javascript:alert(3)"},
        {"label": "Elsewhere", "href": "//evil.example/"}, {"label": "Google", "href": "https://example.com/"}])


urlpatterns = [
    path("api/ai-key/", key), path("api/ai-key/agree/", agree), path("api/fake/", change),
    path("api/s/<str:domain>/ask/", ask),
    path("", include("config.urls")),
]
