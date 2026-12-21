from ninja import NinjaAPI
from renders.api import router as renders_router

from accounts.api import router as auth_router
from assets.api import router as assets_router
from brandkits.api import router as brand_kit_router
from core.api import router as system_router
from core.auth import session_auth
from projects.api import router as projects_router
from scenes.api import router as scenes_router
from studio.api import router as studio_router

api = NinjaAPI(title="adgen API", version="1", auth=session_auth)
api.add_router("", system_router)
api.add_router("/auth", auth_router)
api.add_router("/projects", projects_router)
api.add_router("/projects", brand_kit_router)
api.add_router("/projects", assets_router)
api.add_router("/projects", studio_router)
api.add_router("/projects", scenes_router)
api.add_router("/projects", renders_router)
