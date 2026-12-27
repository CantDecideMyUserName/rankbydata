import ipaddress
import re

import soupsieve
from django import forms

from tracker.access import owned_site

from . import conf
from .models import Competitor, ExclusionRule, normalize_domain, normalize_prefix

MAX_SECTIONS = 50


def parse_sections(text):
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            prefix = normalize_prefix(line)
            if prefix not in out:
                out.append(prefix)
    return out


class TrackingFields(forms.Form):
    scope = forms.ChoiceField(choices=Competitor.SCOPE_CHOICES, widget=forms.RadioSelect, initial=Competitor.SCOPE_ALL)
    sections = forms.CharField(
        required=False, widget=forms.Textarea(attrs={"rows": 4, "placeholder": "/blog/\n/guides/"}),
        help_text="One path per line. Only pages under these paths are checked.",
    )

    def clean(self):
        data = super().clean()
        sections = parse_sections(data.get("sections"))
        if data.get("scope") == Competitor.SCOPE_PREFIXES and not sections:
            self.add_error("sections", "Add at least one section, like /blog/")
        if len(sections) > MAX_SECTIONS:
            self.add_error("sections", "Up to %s sections." % MAX_SECTIONS)
        data["sections"] = sections
        return data


LABEL = re.compile(r"[a-z0-9_]([a-z0-9_-]*[a-z0-9_])?")


class AddCompetitorForm(TrackingFields):
    domain = forms.CharField(max_length=190, widget=forms.TextInput(attrs={"placeholder": "example.com"}))
    name = forms.CharField(max_length=120, required=False, help_text="Optional. Defaults to the domain.")
    field_order = ["domain", "name", "scope", "sections"]

    def __init__(self, data=None, site=None, **kwargs):
        super().__init__(data, **kwargs)
        self.site = site

    def clean_domain(self):
        domain = normalize_domain(self.cleaned_data["domain"])
        parts = domain.split(".")
        if len(parts) < 2 or not all(LABEL.fullmatch(p) for p in parts):
            raise forms.ValidationError("Enter a domain like example.com")
        try:
            ipaddress.ip_address(domain.strip("[]"))
        except ValueError:
            pass
        else:
            raise forms.ValidationError("Enter a domain name, not an IP address.")
        if self.site is not None:
            if normalize_domain(self.site.domain) == domain:
                raise forms.ValidationError("This is your own site. Use Monitor my site instead.")
            if Competitor.objects.filter(site=self.site, domain=domain).exists():
                raise forms.ValidationError("This competitor is already added.")
        return domain

    def save(self):
        data = self.cleaned_data
        return Competitor.objects.create(
            site=self.site,
            domain=data["domain"],
            name=data["name"].strip() or data["domain"],
            scope=data["scope"],
            scope_prefixes=data["sections"] if data["scope"] == Competitor.SCOPE_PREFIXES else [],
        )


class TrackingForm(TrackingFields):
    name = forms.CharField(max_length=120)
    max_pages = forms.IntegerField(
        required=False, min_value=1, max_value=100000, label="Page limit",
        help_text="Most pages to check in one run. Leave empty for the default.",
    )
    active = forms.BooleanField(required=False, label="Check this site every day")
    field_order = ["name", "scope", "sections", "max_pages", "active"]

    def __init__(self, data=None, competitor=None, **kwargs):
        self.competitor = competitor
        if competitor is not None and data is None:
            kwargs["initial"] = {
                "name": competitor.name,
                "scope": competitor.scope,
                "sections": "\n".join(competitor.scope_prefixes or []),
                "max_pages": competitor.max_pages,
                "active": competitor.active,
            }
        super().__init__(data, **kwargs)
        self.fields["max_pages"].widget.attrs["placeholder"] = "Default %s" % conf.get("MAX_PAGES")

    def clean_max_pages(self):
        pages, most = self.cleaned_data["max_pages"], conf.get("MAX_PAGES")
        if pages and pages > most and owned_site(self.competitor.site):
            raise forms.ValidationError("Up to %s pages." % most)
        return pages

    def save(self):
        data, c = self.cleaned_data, self.competitor
        c.name = data["name"].strip() or c.domain
        c.scope = data["scope"]
        c.scope_prefixes = data["sections"] if data["scope"] == Competitor.SCOPE_PREFIXES else []
        c.max_pages = data["max_pages"]
        c.active = data["active"]
        c.save(update_fields=["name", "scope", "scope_prefixes", "max_pages", "active"])
        return c


class ExclusionForm(forms.Form):
    kind = forms.ChoiceField(choices=ExclusionRule.KIND_CHOICES, label="Exclude by")
    value = forms.CharField(
        max_length=500, label="Rule",
        help_text="URL: /tag/ matches paths that start with it, * is a wildcard. CSS: .reviews-widget",
    )
    competitor = forms.ModelChoiceField(
        queryset=Competitor.objects.none(), required=False, empty_label="All sites in this project",
        label="Applies to",
    )

    def __init__(self, data=None, site=None, competitor=None, **kwargs):
        super().__init__(data, **kwargs)
        self.site = site
        self.fields["competitor"].queryset = Competitor.objects.filter(site=site)
        if competitor is not None:
            self.fields["competitor"].initial = competitor.pk

    def clean(self):
        data = super().clean()
        value = (data.get("value") or "").strip()
        if data.get("kind") == ExclusionRule.SELECTOR and value:
            try:
                soupsieve.compile(value)
            except Exception:
                self.add_error("value", "This is not a valid CSS selector.")
        data["value"] = value
        return data

    def save(self):
        data = self.cleaned_data
        rule, _ = ExclusionRule.objects.get_or_create(
            site=self.site, competitor=data.get("competitor"), kind=data["kind"], value=data["value"],
        )
        return rule
