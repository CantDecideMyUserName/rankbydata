import re

EMAIL = re.compile(r"[\w.+-]{1,64}(?:@|%40)[\w-]{1,63}(?:\.[\w-]{1,63})+", re.I)


def hide_emails(text):
    return EMAIL.sub("[email]", text) if "@" in text or "%40" in text else text


def hide_all(value):
    if isinstance(value, str):
        return hide_emails(value)
    if isinstance(value, dict):
        return {k: hide_all(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [hide_all(v) for v in value]
    return value
