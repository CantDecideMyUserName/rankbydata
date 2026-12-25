from django.urls import register_converter


class DomainConverter:
    # needs a dot, so "today" never matches
    regex = r"(?:[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]"

    def to_python(self, value):
        return value

    def to_url(self, value):
        return value


register_converter(DomainConverter, "site")
