"""Main API router."""

from fastapi import APIRouter

from app.api.achievements import router as achievements_router
from app.api.analytics import router as analytics_router
from app.api.api_keys import router as api_keys_router
from app.api.auth import router as auth_router
from app.api.duplicates import router as duplicates_router
from app.api.families import router as families_router
from app.api.health import router as health_router
from app.api.images import router as images_router
from app.api.item_types import router as item_types_router
from app.api.items import router as items_router
from app.api.learning import router as learning_router
from app.api.notifications import router as notifications_router
from app.api.oauth import router as oauth_router
from app.api.outfit_groups import router as outfit_groups_router
from app.api.outfits import router as outfits_router
from app.api.pairings import router as pairings_router
from app.api.photo_matching import router as photo_matching_router
from app.api.photo_suggestions import router as photo_suggestions_router
from app.api.preferences import router as preferences_router
from app.api.split import router as split_router
from app.api.try_on import router as try_on_router
from app.api.users import router as users_router
from app.api.wardrobe_gaps import router as wardrobe_gaps_router
from app.api.weather import router as weather_router

api_router = APIRouter()

# Include sub-routers
api_router.include_router(health_router, tags=["health"])
api_router.include_router(auth_router)
api_router.include_router(api_keys_router)
api_router.include_router(oauth_router)
api_router.include_router(users_router)
api_router.include_router(items_router)
api_router.include_router(duplicates_router)
api_router.include_router(item_types_router)
api_router.include_router(photo_suggestions_router)
api_router.include_router(photo_matching_router)
api_router.include_router(split_router)
api_router.include_router(images_router)
api_router.include_router(preferences_router)
api_router.include_router(families_router)
api_router.include_router(weather_router)
api_router.include_router(outfits_router)
api_router.include_router(outfit_groups_router)
api_router.include_router(pairings_router)
api_router.include_router(notifications_router, prefix="/notifications", tags=["notifications"])
api_router.include_router(analytics_router)
api_router.include_router(learning_router)
api_router.include_router(wardrobe_gaps_router)
api_router.include_router(achievements_router)
api_router.include_router(try_on_router)
