import base64
import json
import zlib

from django.db import models

MARK = "z1:"
SMALL = 400


def pack(value):
    if not isinstance(value, (list, dict)):
        return value
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return value if len(text) < SMALL else _zip(text)


def unpack(value):
    return json.loads(_unzip(value)) if isinstance(value, str) and value.startswith(MARK) else value


def _zip(text):
    return MARK + base64.b64encode(zlib.compress(text.encode("utf-8", "surrogatepass"), 6)).decode("ascii")


def _unzip(value):
    return zlib.decompress(base64.b64decode(value[len(MARK):])).decode("utf-8", "surrogatepass")


# long lists are stored compressed
class PackedJSONField(models.JSONField):
    def deconstruct(self):
        name, _, args, kwargs = super().deconstruct()
        return name, "django.db.models.JSONField", args, kwargs

    def get_db_prep_value(self, value, connection, prepared=False):
        return super().get_db_prep_value(pack(value), connection, prepared)

    def from_db_value(self, value, expression, connection):
        return unpack(super().from_db_value(value, expression, connection))


class PackedTextField(models.TextField):
    def deconstruct(self):
        name, _, args, kwargs = super().deconstruct()
        return name, "django.db.models.TextField", args, kwargs

    def get_db_prep_value(self, value, connection, prepared=False):
        if isinstance(value, str) and (len(value) >= SMALL or value.startswith(MARK)):
            value = _zip(value)
        return super().get_db_prep_value(value, connection, prepared)

    def from_db_value(self, value, expression, connection):
        return _unzip(value) if value and value.startswith(MARK) else value
