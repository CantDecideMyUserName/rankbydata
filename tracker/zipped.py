import json
import zlib

from django.db import models


def zipped(value):
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return zlib.compress(text.encode("utf-8", "surrogatepass"), 6)


def unzipped(data):
    return json.loads(zlib.decompress(data).decode("utf-8", "surrogatepass"))


# JSON nobody searches, stored compressed
class ZippedJSONField(models.BinaryField):
    def deconstruct(self):
        name, _, args, kwargs = super().deconstruct()
        return name, "django.db.models.BinaryField", args, kwargs

    def get_db_prep_value(self, value, connection, prepared=False):
        return super().get_db_prep_value(zipped(value), connection, prepared)

    def from_db_value(self, value, expression, connection):
        return None if value is None else unzipped(bytes(value))
