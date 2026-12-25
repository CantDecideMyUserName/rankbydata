import json
from functools import cache

from django import template
from django.contrib.staticfiles import finders
from django.utils.safestring import mark_safe

register = template.Library()


@cache
def icons():
    # same drawings as window.ICONS
    with open(finders.find("dash/kit/icons.js"), encoding="utf-8") as f:
        text = f.read()
    return json.loads(text[text.index("{"):text.rindex("}") + 1])


@register.simple_tag
def icon(name):
    return mark_safe(f'<span class="i" data-ico="{name}" aria-hidden="true">{icons()[name]}</span>')
