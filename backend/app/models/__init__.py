from app.models.achievement import AchievementUnlock
from app.models.api_key import ApiKey
from app.models.family import Family, FamilyInvite
from app.models.identity import UserIdentity
from app.models.item import ClothingItem, ItemHistory, ItemImage, ItemNotDuplicate, WashHistory
from app.models.item_type import CustomItemType
from app.models.learning import (
    ItemPairScore,
    OutfitPerformance,
    StyleInsight,
    UserLearningProfile,
)
from app.models.notification import Notification, NotificationSettings
from app.models.outfit import (
    FamilyOutfitRating,
    Outfit,
    OutfitGroup,
    OutfitItem,
    OutfitWear,
    UserFeedback,
)
from app.models.photo_suggestion import (
    PhotoSearchHint,
    PhotoSuggestion,
    PhotoSuggestionImage,
    PhotoSuggestionStatus,
    PhotoView,
)
from app.models.preference import UserPreference
from app.models.schedule import Schedule, ScheduleMember
from app.models.try_on import GarmentTryOn, GarmentTryOnStatus, OutfitTryOn, TryOnPhoto
from app.models.user import User
from app.models.wardrobe_want import WantStatus, WardrobeWant

__all__ = [
    "AchievementUnlock",
    "ApiKey",
    "Family",
    "FamilyInvite",
    "User",
    "UserIdentity",
    "UserPreference",
    "UserLearningProfile",
    "ItemPairScore",
    "OutfitPerformance",
    "StyleInsight",
    "NotificationSettings",
    "Schedule",
    "ScheduleMember",
    "ClothingItem",
    "CustomItemType",
    "ItemHistory",
    "ItemImage",
    "ItemNotDuplicate",
    "WashHistory",
    "FamilyOutfitRating",
    "Outfit",
    "OutfitGroup",
    "OutfitItem",
    "OutfitWear",
    "UserFeedback",
    "Notification",
    "PhotoSearchHint",
    "PhotoSuggestion",
    "PhotoSuggestionImage",
    "PhotoSuggestionStatus",
    "PhotoView",
    "WardrobeWant",
    "GarmentTryOn",
    "GarmentTryOnStatus",
    "OutfitTryOn",
    "TryOnPhoto",
    "WantStatus",
]

# Registers the filter that hides deleted items from every query; imported last because it
# reads the models above.
from app.models import soft_delete  # noqa: E402, F401
