import re
import unicodedata

from .clocks import GLUED, MAX_CLOCK, SPELLED, YEAR, is_clock

MONTHS = (
    "jan january feb february mar march apr april may jun june jul july aug august "
    "sep sept september oct october nov november dec december"
)
DAYS = "mon monday tue tues tuesday wed wednesday thu thur thurs thursday fri friday sat saturday sun sunday"
DATE_WORDS = set(
    (MONTHS + " " + DAYS + " am pm at on of and to th st nd rd today yesterday tomorrow ago "
     "updated last published posted modified reviewed min mins minute minutes hour hours hr hrs "
     "day days week weeks month months year years sec secs second seconds gmt utc bst").split()
)
MONTH_WORDS = set(MONTHS.split())
NUMBER_TOKEN = re.compile("^[£$€¥₹+\\-\u2212~≈#]*\\d[\\d.,:/\\-\u2013]*(st|nd|rd|th|am|pm|k|m|%|x)?$", re.I)
SPACE_BEFORE_PUNCT = re.compile(r" ([.,;:!?)%])")
CONTROLS = re.compile("[\x00-\x1f\x7f]")
WORD_SPLIT = re.compile(r"[\s,|()\[\]•·:]+")


# seconds to weeks
RANKS = {word: rank for rank, words in enumerate((
    "s sec secs second seconds sek sekunde sekunden seconde secondes seg segundo segundos secondo secondi seconden "
    "sekunda sekundy sekund सेकेन्ड सेकेण्ड",
    "m min mins minute minutes minuten mn minuto minutos minuti minuut minuta minuty minut मिनेट मिनट",
    "h hr hrs hour hours std stunde stunden heure heures hora horas ora ore uur uren godz godzina godziny godzin घण्टा घन्टा",
    "d day days tag tage tagen j jour jours día días dia dias giorno giorni dag dagen dzień dni दिन",
    "w wk wks week weeks woche wochen semaine semaines semana semanas settimana settimane weken tydzień tygodnie tygodni हप्ता साता",
), 1) for word in words.split()}
# said just before a countdown
ENDING = set("ends expires left remaining countdown endet noch termina quedan reste scade".split())
STARTING = ENDING | {"closes", "opens", "starts", "begins", "launches"}
MAX_ENDING = 6
UNITS = {"day", "days", "week", "weeks", "month", "months", "year", "years"} | SPELLED
PERCENT = re.compile(r"\d\s?[%‰]|%\s?\d")
PHONE = re.compile(r"\+?\(?\d[\d\s().\u2010-\u2013/-]{5,24}\d")
SPACED = re.compile(r"\d{1,3}(?:[.\s]\d{3})+")
CURRENCY = set("usd eur gbp aud cad nzd inr npr rs chf sek nok dkk pln jpy aed zar sgd kr zł r$".split())
COUNTED = set("view views viewed viewing pageview pageviews visitor visitors hits".split())
COUNTER = COUNTED | set(
    "page post article product total times time today people person users online now right this unique so far currently has "
    "have been is are by the all of on".split()
)


def is_noise_line(line):
    if is_clock(line, alone=False):
        return True
    return not _is_worth(line) and (_is_bare(line) or _is_counter(line))


# before snapshot version 4
def was_noise_line(line):
    return is_clock(line) or _is_bare(line)


def has_currency(line):
    return any(unicodedata.category(c) == "Sc" for c in line)


def is_currency(line):
    return len(line) <= 4 and (line.lower().strip(".") in CURRENCY or has_currency(line) and not any(map(str.isdigit, line)))


def _is_worth(line):
    if any(map(str.isdigit, line)) and has_currency(line) or PERCENT.search(line) or _is_phone(line):
        return True
    tokens = WORD_SPLIT.split(line.lower())
    return any(NUMBER_TOKEN.match(a) and b.strip(".;!") in UNITS for a, b in zip(tokens, tokens[1:]))


def _is_phone(line):
    if not PHONE.fullmatch(line):
        return False
    groups = re.findall(r"\d+", line)
    digits, sizes = sum(map(len, groups)), [len(g) for g in groups]
    if not 7 <= digits <= 15:
        return False
    if line[0] in "+(":
        return True
    if len(groups) == 1:
        return digits >= 9
    years = [bool(YEAR.match(g)) for g in groups]
    if all(years) or any(years) and digits <= 8:
        return False
    if SPACED.fullmatch(line):
        # 123 456 789 is a phone, 1 234 567 is not
        return digits >= 9 and sizes[0] == 3 and "." not in line
    if set(sizes) == {2}:
        return len(groups) in (4, 5) and [int(g) for g in groups] != list(range(int(groups[0]), int(groups[0]) + len(groups)))
    return max(sizes) >= 3


def _is_counter(line):
    tokens = [t.strip(".;!") for t in WORD_SPLIT.split(line.lower())]
    tokens = [t for t in tokens if t]
    words = {t for t in tokens if not NUMBER_TOKEN.match(t)}
    return len(words) < len(tokens) and not COUNTED.isdisjoint(words) and COUNTER.issuperset(words)


def _is_bare(line):
    tokens = [t.strip(".;!") for t in WORD_SPLIT.split(line.lower())]
    tokens = [t for t in tokens if t and t not in ("-", "\u2013", "\u2014", "/")]
    if not tokens:
        return True
    has_value = False
    for tok in tokens:
        if NUMBER_TOKEN.match(tok):
            has_value = True
        elif tok in DATE_WORDS:
            has_value = has_value or tok[:3] in MONTH_WORDS
        else:
            return False
    return has_value


# "11 Days" as (4, 1), one pair per unit
def _spans(line):
    tokens = [t.strip(".;!") for t in WORD_SPLIT.split(GLUED.sub(" ", line.lower()))]
    tokens = [t for t in tokens if t]
    if not tokens or len(tokens) > 12 or len(tokens) % 2:
        return []
    ranks = [RANKS.get(unit, 0) for unit in tokens[1::2]]
    return ranks if all(ranks) and all(n.isdecimal() for n in tokens[::2]) else []


# two may be terms or durations
def _falls(ranks):
    return len(ranks) > 2 and all(a > b for a, b in zip(ranks, ranks[1:]))


def _is_ending(line):
    words = [w for w in WORD_SPLIT.split(line.lower()) if w]
    if not words or len(words) > MAX_ENDING:
        return False
    return words[-1] in ENDING or words[-1] == "in" and words[-2:-1] != [] and words[-2] in STARTING


# lines of a clock that runs down
def countdown(lines):
    found, chain = set(), []
    spans = [_spans(line) if len(line) <= MAX_CLOCK else [] for line in lines]
    for i, ranks in enumerate([*spans, []]):
        if chain and ranks and ranks[0] < spans[chain[-1]][-1]:
            chain.append(i)
            continue
        if chain and (_falls([r for j in chain for r in spans[j]]) or chain[0] and _is_ending(lines[chain[0] - 1])):
            found.update(chain)
        chain = [i] if ranks else []
    return found


def clean_text(value):
    return " ".join(CONTROLS.sub(" ", value or "").split())
