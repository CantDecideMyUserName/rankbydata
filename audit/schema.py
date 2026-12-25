from collections import Counter

# as competitors/structured writes it
BROKEN = "Not valid JSON"
FULL = 600
OFFER = ("review", "aggregateRating", "offers")
SOFTWARE = "SoftwareApplication MobileApplication WebApplication VideoGame".split()
LOCAL = ("LocalBusiness Restaurant CafeOrCoffeeShop Bakery BarOrPub FoodEstablishment Store ClothingStore HardwareStore "
         "Dentist MedicalClinic Physician Pharmacy Hospital LegalService Attorney Notary AccountingService "
         "FinancialService InsuranceAgency RealEstateAgent TravelAgency Hotel Motel Hostel BedAndBreakfast Resort "
         "LodgingBusiness AutoRepair AutoDealer Plumber Electrician RoofingContractor HVACBusiness Locksmith "
         "HousePainter GeneralContractor HomeAndConstructionBusiness ProfessionalService HairSalon BeautySalon NailSalon "
         "DaySpa ExerciseGym SportsActivityLocation ChildCare SelfStorage DryCleaningOrLaundry EmploymentAgency").split()
EVENT = ("Event MusicEvent SportsEvent TheaterEvent BusinessEvent EducationEvent Festival ComedyEvent ExhibitionEvent "
         "ScreeningEvent FoodEvent LiteraryEvent SaleEvent SocialEvent VisualArtsEvent DanceEvent ChildrensEvent").split()
POST = ("author", "datePublished", ("text", "image", "video"))

# required, a tuple: any one
# https://developers.google.com/search/docs/appearance/structured-data/search-gallery, read 2026-12-24
REQUIRED = {
    "BreadcrumbList": ("itemListElement",),
    "Product": ("name", OFFER),
    "Recipe": ("name", "image"),
    "VideoObject": ("name", "thumbnailUrl", "uploadDate"),
    "JobPosting": ("title", "description", "datePosted", "hiringOrganization", ("jobLocation", "jobLocationType")),
    "Course": ("name", "description"),
    "Dataset": ("name", "description"),
    "Movie": ("name", "image"),
    "QAPage": ("mainEntity",),
    "ProfilePage": ("mainEntity",),
    "DiscussionForumPosting": POST,
    "SocialMediaPosting": POST,
    "VacationRental": ("name", "image", "identifier", "containsPlace", ("latitude", "geo")),
    "Review": ("author", "itemReviewed", "reviewRating"),
    "AggregateRating": ("itemReviewed",),
    "EmployerAggregateRating": ("itemReviewed",),
    **{name: ("name", "address") for name in LOCAL},
    **{name: ("name", "startDate", "location") for name in EVENT},
}
RATED = ("aggregateRating", "review")


def _first(fields, name):
    return any(f == name or f.startswith(name + ".") for f in fields)


def _crumbs(count):
    base = "itemListElement"
    names = count[f"{base}.name"] + count[f"{base}.item.name"]
    places = count[f"{base}.position"]
    out = []
    if not places:
        out.append(f"{base}.position")
    if names < max(places, 1):
        out.append(f"{base}.name")
    if places > 1 and not any(f.startswith(f"{base}.item") for f in count):
        out.append(f"{base}.item")
    return out


def _software(fields):
    # needs a rating too
    if not any(_first(fields, n) for n in RATED):
        return []
    price = any(f in fields for f in ("offers.price", "offers.lowPrice", "offers.priceSpecification.price"))
    return [n for n, there in (("name", _first(fields, "name")), ("offers.price", price)) if not there]


def _offers(fields):
    if not _first(fields, "offers") or _first(fields, "offers.offers"):
        return []
    price = any(f in fields for f in ("offers.price", "offers.lowPrice", "offers.priceSpecification.price"))
    # an offer elsewhere
    return [] if price or "offers" in fields else ["offers.price"]


def read(lines):
    broken = BROKEN in lines
    if len(lines) >= FULL:
        return broken, []
    types = {}
    for line in lines:
        if line == BROKEN:
            continue
        name, _, rest = line.split(": ", 1)[0].partition(".")
        for one in name.split("/"):
            types.setdefault(one, Counter())[rest] += 1
    out = []
    for name, fields in sorted(types.items()):
        missing = []
        for need in REQUIRED.get(name, ()):
            options = need if isinstance(need, tuple) else (need,)
            if not any(_first(fields, o) for o in options):
                missing.append(" or ".join(options))
        if name == "BreadcrumbList" and not missing:
            missing = _crumbs(fields)
        if name in SOFTWARE:
            missing = _software(fields)
        if name == "Product":
            missing += _offers(fields)
        out += [[name, field] for field in missing]
    return broken, out
