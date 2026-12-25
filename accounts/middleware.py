NO_STORE = ("/api/", "/share/", "/mcp")


class PrivateMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        # Cloudflare caches .csv by default
        if not response.has_header("Cache-Control"):
            private = request.path_info.startswith(NO_STORE) or response.has_header("Content-Disposition")
            response["Cache-Control"] = "private, no-store" if private else "private, no-cache"
        return response
