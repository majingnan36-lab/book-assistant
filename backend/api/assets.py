from starlette.staticfiles import StaticFiles
from starlette.responses import Response


# Keep the original asset URLs available while clients refresh their page shells.
LEGACY_ENTRY_POINTS = {
    "app.js", "shelf.js", "roundtable.js", "model-observation.js",
}

LEGACY_ASSETS = {
    "shelf.css": "pages/shelf/styles.css",
    "observation.css": "shared/observatory.css",
    "roundtable.css": "pages/roundtable/styles.css",
    "model-observation.css": "shared/observatory.css",
    "style.css": "shared/style.css",
    "sse.js": "shared/sse.js",
    "reply-markdown.js": "shared/reply-markdown.js",
}


class FrontendAssets(StaticFiles):
    async def get_response(self, path, scope):
        if path in LEGACY_ENTRY_POINTS:
            return Response('import("/assets/dist/book-ui.js");', media_type="text/javascript")
        target = LEGACY_ASSETS.get(path)
        if target and path.endswith(".js"):
            return Response(f'export * from "/assets/{target}";', media_type="text/javascript")
        response = await super().get_response(target or path, scope)
        # The entry module has a stable name but points at versioned page chunks.
        if path == "dist/book-ui.js" or path.endswith(".css"):
            response.headers["Cache-Control"] = "no-cache"
        return response
