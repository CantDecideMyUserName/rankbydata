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
    if len(text) < SMALL:
        return value
    return MARK + base64.b64encode(zlib.compress(text.encode("utf-8", "surrogatepass"), 6)).decode("ascii")


def unpack(value):
    if isinstance(value, str) and value.startswith(MARK):
        return json.loads(zlib.decompress(base64.b64decode(value[len(MARK):])).decode("utf-8", "surrogatepass"))
    return value


# long lists are stored compressed
class PackedJSONField(models.JSONField):
    def deconstruct(self):
        name, _, args, kwargs = super().deconstruct()
        return name, "django.db.models.JSONField", args, kwargs

    def get_db_prep_value(self, value, connection, prepared=False):
        return super().get_db_prep_value(pack(value), connection, prepared)

    def from_db_value(self, value, expression, connection):
        return unpack(super().from_db_value(value, expression, connection))
