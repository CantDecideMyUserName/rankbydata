from django.conf import settings


def look(request):
    return {"look": settings.LOOK, "look_icon": f"dash/icon-{settings.LOOK}.svg"}
