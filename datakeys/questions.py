import re

# first words of a question
WORDS = {
    "en": "what why how when where who which can is are do does will should",
    "de": "was warum wie wann wo wer welche welcher welches kann ist sind wieso wofür",
    "fr": "que quoi quel quelle quels quelles pourquoi comment quand où qui combien est-ce",
    "es": "qué que por qué cómo como cuándo cuando dónde donde quién quien cuál cual cuánto cuanto",
    "it": "che cosa perché come quando dove chi quale quanto",
    "pt": "o que por que como quando onde quem qual quanto",
    "nl": "wat waarom hoe wanneer waar wie welke kan is hoeveel",
    "sv": "vad varför hur när var vem vilken", "da": "hvad hvorfor hvordan hvornår hvor hvem hvilken",
    "no": "hva hvorfor hvordan når hvor hvem hvilken", "pl": "co dlaczego jak kiedy gdzie kto który ile czy",
}


# RE2 text for tools that filter
def pattern(language):
    words = WORDS.get(language)
    return f"^({'|'.join(dict.fromkeys(words.split()))}) " if words else None


def is_question(text, language):
    found = pattern(language)
    return text.rstrip().endswith("?") or bool(found and re.match(found, text.lower()))
