from django.http import Http404


# the dashboard answers these addresses
def elsewhere(request, **kwargs):
    raise Http404
