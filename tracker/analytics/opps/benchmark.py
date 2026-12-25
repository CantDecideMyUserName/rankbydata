import math

SOURCE = {
    "name": "Advanced Web Ranking, Google Organic CTR Study",
    "url": "https://www.advancedwebranking.com/free-seo-tools/google-organic-ctr",
    "published": "October 2026 data",
    "accessed": "2026-11-23",
    "note": "Branded vs. Unbranded view: Google US, all devices, positions 1 to 20, from Search Console data.",
}

# AWR study, Oct 2026 data, read 2026-11-23
# https://www.advancedwebranking.com/free-seo-tools/google-organic-ctr
CTR = {
    1: 0.2158, 2: 0.1041, 3: 0.0578, 4: 0.0354, 5: 0.0225, 6: 0.0152, 7: 0.0110, 8: 0.0087, 9: 0.0072,
    10: 0.0062, 11: 0.0057, 12: 0.0058, 13: 0.0062, 14: 0.0064, 15: 0.0065, 16: 0.0059, 17: 0.0064,
    18: 0.0063, 19: 0.0065, 20: 0.0060,
}

# same chart, "Branded" line
CTR_BRANDED = {
    1: 0.2637, 2: 0.1553, 3: 0.1131, 4: 0.0828, 5: 0.0588, 6: 0.0432, 7: 0.0332, 8: 0.0309, 9: 0.0276,
    10: 0.0286, 11: 0.0293, 12: 0.0327, 13: 0.0331, 14: 0.0349, 15: 0.0351, 16: 0.0365, 17: 0.0319,
    18: 0.0295, 19: 0.0237, 20: 0.0220,
}

MAX_POSITION = max(CTR)


def whole_position(position):
    if position is None:
        return None
    return max(1, math.floor(position + 0.5))


def expected_ctr(position, branded=False):
    n = whole_position(position)
    if n is None or n > MAX_POSITION:
        return None
    return (CTR_BRANDED if branded else CTR)[n]
