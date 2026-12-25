import re
import unicodedata
from dataclasses import dataclass

MASK = "\u0001"
YEAR = re.compile(r"^(?:19|20)\d\d$")
NUMERIC = re.compile(
    r"^(?:\d{1,2}[./-]\d{1,2}[./-](?:\d{4}|\d{2})|\d{4}[./-]\d{1,2}[./-]\d{1,2})\.?(?:[ ,T]+\d{1,2}:\d{2}(?::\d{2})?)?$"
    r"|^\d{1,2}:\d{2}(?::\d{2})?$"
)
GLUED = re.compile(r"(?<=\d)(?=[^\W\d_])|(?<=[^\W\d_])(?=\d)")
STAMP = r"\b\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d(?:[.,]\d{1,9})?)?(?:Z\b|[+-]\d\d:?\d\d\b)?"
COUNT = r"(?<![\w.,])\d{1,3}(?:[.,\s]?\d{3}){0,4}(?:[.,]\d{1,2})?\s?(?:k|m|tsd\.?|mio\.?|tys\.?)?\+?"
VIEWS = (
    COUNT + r"\s?(?:total |unique )?(?:(?:page\s?)?views?\b(?! (?:of|over|from)\b)|seitenaufrufe\b|aufrufe\b|vues\b"
    r"|visualizaciones\b|visualizzazioni\b|visualizações\b|weergaven\b|keer bekeken\b|wyświetle(?:ń|nia)\b|odsłon\b)"
    r"|\b(?:(?:page\s?)?views|aufrufe|vues)\s?[:|]\s?" + COUNT + r"|\bviewed " + COUNT + r" times?\b"
)
# "3h" is a clock, "3 hours" is a term
SPELLED = set(
    "second seconds minute minutes hour hours sekunde sekunden stunde stunden seconde secondes heure heures segundo "
    "segundos minuto minutos hora horas secondo secondi minuti ora ore seconden minuut minuten uur uren sekunda sekundy "
    "sekund sekundę minuta minuty minut minutę godzina godziny godzin godzinę सेकेन्ड सेकेण्ड मिनेट मिनट घण्टा घन्टा".split()
)
SPLIT = re.compile(r"[\s,|()\[\]•·:;.!/\u2013\u2014\u2212'’\u0964-]+")
MAX_CLOCK = 120


@dataclass
class Language:
    months: str
    short_months: str
    days: str
    # seconds to hours stand alone
    clock: str
    # days to years need "ago"
    calendar: str
    # beside a date, such as updated
    labels: str
    # carry no meaning alone
    filler: str
    # {n} number, {u} unit
    ago: str

    def __post_init__(self):
        for name in ("months", "short_months", "days", "clock", "calendar", "labels", "filler"):
            setattr(self, name, set(getattr(self, name).split()))
        self.words = (self.months | self.short_months | self.days | self.clock | self.calendar | self.labels
                      | self.filler)


LANGUAGES = [
    Language(
        "january february march april may june july august september october november december",
        "jan feb mar apr jun jul aug sep sept oct nov dec",
        "monday tuesday wednesday thursday friday saturday sunday mon tue tues wed thu thur thurs fri sat sun",
        "s sec secs second seconds m min mins minute minutes h hr hrs hour hours",
        "d day days w wk wks week weeks mo mos month months y yr yrs year years",
        "updated published posted modified reviewed edited today yesterday",
        "last on at of the and st nd rd th am pm gmt utc bst est edt cet ago",
        r"\b(?:about |over |almost |less than )?(?:\d+|an?|one)\s?(?:{u})\.?\s+ago\b|\bjust (?:now|in)\b(?=\W|$)",
    ),
    Language(
        "januar jänner februar märz april mai juni juli august september oktober november dezember",
        "jan feb mär mrz apr jun jul aug sep sept okt nov dez",
        "montag dienstag mittwoch donnerstag freitag samstag sonnabend sonntag mo di mi do fr sa so",
        "sek sekunde sekunden min minute minuten std stunde stunden h",
        "tag tage tagen woche wochen monat monate monaten jahr jahre jahren",
        "aktualisiert veröffentlicht stand geändert heute gestern erstellt",
        "am um den der vom zuletzt uhr vor und mez mesz",
        r"\bvor\s+(?:etwa |ca\.? |rund |über )?(?:\d+|einer|einem)\s?(?:{u})\b\.?|\b(?:gerade eben|soeben)\b",
    ),
    Language(
        "janvier février fevrier mars avril mai juin juillet août aout septembre octobre novembre décembre decembre",
        "janv févr fév avr juil sept oct nov déc",
        "lundi mardi mercredi jeudi vendredi samedi dimanche lun mar mer jeu ven sam dim",
        "s sec seconde secondes min minute minutes h heure heures mn",
        "j jour jours sem semaine semaines mois an ans année années",
        "publié publiée modifié modifiée actualisé jour mis mise aujourd hui hier",
        "le la les l à a du de d er et dernière il y",
        r"\bil y a\s+(?:environ |plus de )?(?:\d+|une?)\s?(?:{u})\b\.?|à l['’]instant",
    ),
    Language(
        "enero febrero marzo abril mayo junio julio agosto septiembre setiembre octubre noviembre diciembre",
        "ene feb mar abr may jun jul ago sep sept oct nov dic",
        "lunes martes miércoles miercoles jueves viernes sábado sabado domingo lun mar mié jue vie sáb dom",
        "s seg segundo segundos min minuto minutos h hora horas",
        "d día días dia dias semana semanas mes meses año años",
        "publicado publicada actualizado actualizada modificado hoy ayer",
        "el la los las a de del y última hrs hace",
        r"\bhace\s+(?:unos |unas |casi |más de )?(?:\d+|una?)\s?(?:{u})\b\.?|\bahora mismo\b",
    ),
    Language(
        "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre",
        "gen feb mar apr mag giu lug ago set sett ott nov dic",
        "lunedì martedì mercoledì giovedì venerdì sabato domenica lun mar mer gio ven sab dom",
        "s sec secondo secondi min minuto minuti h ora ore",
        "g gg giorno giorni settimana settimane mese mesi anno anni",
        "pubblicato pubblicata aggiornato aggiornata aggiornamento modificato oggi ieri",
        "il lo la alle del di ultimo ultima e fa",
        r"(?:\b(?:\d+|una|uno)\s?|\bun['’]?\s?)(?:{u})\.?\s+fa\b|\bproprio ora\b",
    ),
    Language(
        "janeiro fevereiro março marco abril maio junho julho agosto setembro outubro novembro dezembro",
        "jan fev mar abr mai jun jul ago set out nov dez",
        "segunda terça terca quarta quinta sexta sábado sabado domingo feira seg ter qua qui sex sáb dom",
        "s seg segundo segundos min minuto minutos h hora horas",
        "d dia dias semana semanas mês mes meses ano anos",
        "publicado publicada atualizado atualizada atualização modificado hoje ontem",
        "o a às as de do da em última e há atrás",
        r"\bhá\s+(?:cerca de |mais de )?(?:\d+|uma?)\s?(?:{u})\b\.?(?:\s+atrás\b)?|\b(?:\d+|uma?)\s?(?:{u})\.?\s+atrás\b"
        r"|\bagora mesmo\b",
    ),
    Language(
        "januari februari maart april mei juni juli augustus september oktober november december",
        "jan feb mrt apr jun jul aug sep sept okt nov dec",
        "maandag dinsdag woensdag donderdag vrijdag zaterdag zondag ma di wo do vr za zo",
        "sec seconde seconden min minuut minuten u uur uren",
        "d dag dagen week weken wk maand maanden jaar jaren",
        "gepubliceerd bijgewerkt geplaatst gewijzigd laatst vandaag gisteren",
        "op om het de van en geleden",
        r"\b(?:ongeveer |ruim |bijna )?(?:\d+|een|één)\s?(?:{u})\.?\s+geleden\b|\b(?:zojuist|zonet|net binnen)\b",
    ),
    Language(
        "stycznia lutego marca kwietnia maja czerwca lipca sierpnia września października listopada grudnia styczeń "
        "luty marzec kwiecień maj czerwiec lipiec sierpień wrzesień październik listopad grudzień",
        "sty lut mar kwi cze lip sie wrz paź lis gru",
        "poniedziałek wtorek środa czwartek piątek sobota niedziela pon wt śr czw pt sob niedz ndz",
        "s sek sekunda sekundy sekund sekundę min minuta minuty minut minutę g godz godzina godziny godzin godzinę",
        "d dzień dni tydzień tygodnie tygodni mies miesiąc miesiące miesięcy rok lata lat",
        "opublikowano aktualizacja zaktualizowano zmieniono dzisiaj dziś wczoraj dodano",
        "o r w z dnia ostatnia temu i",
        r"\b(?:około |ponad )?(?:\d+\s?)?(?:{u})\.?\s+temu\b|\bprzed chwilą\b",
    ),
    Language(
        "बैशाख वैशाख जेठ जेष्ठ ज्येष्ठ असार आषाढ साउन श्रावण भदौ भाद्र असोज आश्विन कात्तिक कार्तिक मंसिर मङ्सिर पुस पुष पौष "
        "माघ फागुन फाल्गुन चैत चैत्र जनवरी फेब्रुअरी मार्च अप्रिल मे मई जुन जुलाई अगस्ट अगस्त सेप्टेम्बर अक्टोबर नोभेम्बर "
        "डिसेम्बर",
        "",
        "आइतबार आइतवार सोमबार सोमवार मंगलबार मंगलवार मङ्गलबार मङ्गलवार बुधबार बुधवार बिहीबार बिहिबार बिहीवार शुक्रबार "
        "शुक्रवार शनिबार शनिवार",
        "सेकेन्ड सेकेण्ड मिनेट मिनट घण्टा घन्टा",
        "दिन हप्ता साता महिना वर्ष साल",
        "प्रकाशित अपडेट अद्यावधिक मिति आज हिजो सम्पादित",
        "गते बजे मा को अन्तिम पटक भएको साल अघि अगाडि पहिले बिहान दिउँसो बेलुका साँझ राति",
        r"(?<!\d)(?:\d+|एक)\s?(?:{u})\s?(?:अघि|अगाडि|पहिले)|भर्खरै",
    ),
]

JA_AGO = r"(?<!\d)\d+\s?(?:秒|分|時間|日|週間|か月|ヶ月|カ月|ヵ月|年)前|たった今"
JA_TIME = re.compile(
    r"(?:\d{2,4}年)?\d{1,2}月\d{1,2}日|\d{4}年\d{1,2}月|\d{1,2}時(?:\d{1,2}分)?|\d{1,2}:\d{2}|\d{4}[/.-]\d{1,2}[/.-]\d{1,2}"
)
JA_WORDS = re.compile(
    r"[月火水木金土日]曜日?|\([月火水木金土日祝・]+\)|午前|午後|最終更新日?|更新日?時?|公開日?時?|投稿日?時?|掲載日?時?|配信日?時?"
    r"|今日|昨日|本日|現在"
)
RELATIVE = re.compile(
    "|".join([lang.ago.replace("{u}", "|".join(sorted(lang.clock | lang.calendar, key=len, reverse=True)))
              for lang in LANGUAGES] + [JA_AGO, STAMP, VIEWS]), re.I)


# the line without relative times and counters
def still(line):
    return RELATIVE.sub(MASK, line) if line else line


def _spoken(lang, tokens, masked, alone):
    if not all(t.isdecimal() or t in lang.words for t in tokens):
        return False
    if masked:
        return True
    numbers = [t for t in tokens if t.isdecimal()]
    if not numbers:
        return False
    seen = set(tokens)
    if seen & lang.labels or seen & lang.months:
        return True
    if seen & lang.short_months and (len(numbers) > 1 or seen & lang.days - lang.short_months):
        return True
    if seen & lang.days and any(YEAR.match(n) for n in numbers):
        return True
    pairs = zip(tokens, tokens[1:])
    clock = lang.clock if alone else lang.clock - SPELLED
    return any(a.isdecimal() and (b in clock or b in lang.calendar and len(b) == 1) for a, b in pairs)


# nothing but a date, a time or a view counter
def is_clock(line, alone=True):
    line = unicodedata.normalize("NFKC", line or "").strip()
    if not line or len(line) > MAX_CLOCK:
        return False
    if NUMERIC.match(line):
        return True
    rest = still(line)
    masked = MASK in rest
    tokens = [t for t in SPLIT.split(GLUED.sub(" ", rest.replace(MASK, " ").lower())) if t]
    if any(_spoken(lang, tokens, masked, alone) for lang in LANGUAGES):
        return True
    bare, times = JA_TIME.subn("", rest.replace(MASK, ""))
    return bool(times or masked) and not SPLIT.sub("", JA_WORDS.sub("", bare))
