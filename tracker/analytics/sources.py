UNAVAILABLE = "unavailable"
# what Google leaves out
AI_GONE = {"ai": {"query"}, "ai_disc": {"query", "device"}}


def _ai_source(kind, levels, need):
    # Google shares no searches here
    if need == "branded" or AI_GONE[kind] & {*levels, need}:
        return UNAVAILABLE
    asked = {need} - {None, "page"}
    codes = {*(levels & {"country", "device"}), *asked}
    if not codes:
        return "type_page_day" if need == "page" or "page" in levels else "type_site_day"
    if len(codes) > 1 or "page" in levels or need == "page":
        return "live"
    return f"{kind}_{codes.pop()}_day"


def choose_source(ctx, need=None):
    levels = ctx.filters.levels
    q, p = "query" in levels, "page" in levels
    c, d = "country" in levels, "device" in levels
    if ctx.state.search_type in AI_GONE:
        return _ai_source(ctx.state.search_type, levels, need)
    if ctx.state.search_type != "web":
        if q or c or d:
            return UNAVAILABLE
        if need is None:
            return "type_page_day" if p else "type_site_day"
        if need == "page":
            return "type_page_day"
        return UNAVAILABLE
    if c or d:
        only = levels == {"country"} and "country" or levels == {"device"} and "device"
        if only and need in (None, only):
            return f"{only}_day"
        return "live"
    if need is None:
        return {(False, False): "site_day", (True, False): "query_day",
                (False, True): "page_day", (True, True): "query_page_day"}[(q, p)]
    if need == "query":
        return "query_page_day" if p else "query_day"
    if need == "page":
        return "query_page_day" if q else "page_day"
    if need in ("country", "device"):
        return f"{need}_day" if not (q or p) else "live"
    if need == "branded":
        return {(False, False): "site_day+query_day", (True, False): "query_day",
                (False, True): "page_day+query_page_day", (True, True): "query_page_day"}[(q, p)]
    raise ValueError(f"unknown need {need}")


def unavailable_code(ctx):
    levels = ctx.filters.levels
    if ctx.state.search_type in AI_GONE:
        return "non_web_filter" if AI_GONE[ctx.state.search_type] & levels else "non_web"
    if ctx.state.search_type != "web" and levels & {"query", "country", "device"}:
        return "non_web_filter"
    return "non_web"
