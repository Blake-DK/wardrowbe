import { CLOTHING_TYPE_VALUES, OCCASION_VALUES } from '@/lib/generated/garment-vocabulary';
import type { ApiErrorParams } from '@/lib/api';

// API response types matching backend schemas

export interface ItemTags {
  colors: string[];
  primary_color?: string;
  pattern?: string;
  material?: string;
  style: string[];
  season: string[];
  formality?: string;
  fit?: string;
  logprobs_confidence?: number;
  // User-owned keys. The AI never emits these.
  size?: string;
  care_instructions?: string;
  source_url?: string;
  article_number?: string;
  // Tag keys changed by hand. Maintained by the server; "re-analyse and replace" leaves these alone.
  user_edited_keys?: string[];
}

export interface Item {
  id: string;
  user_id: string;
  type: string;
  subtype?: string | null;
  name?: string;
  brand?: string;
  notes?: string;
  purchase_date?: string | null;
  // A decimal string ("12.50"): the API sends money as text so no cents are lost.
  purchase_price?: string | null;
  // Bought secondhand, thrifted or vintage.
  secondhand: boolean;
  favorite: boolean;
  quantity?: number;
  image_path: string;
  thumbnail_path?: string;
  medium_path?: string;
  original_image_path?: string | null;
  image_url?: string;
  thumbnail_url?: string;
  medium_url?: string;
  // The photo is a stand-in until the garment's own is found.
  photo_missing?: boolean;
  tags: ItemTags;
  colors: string[];
  primary_color?: string;
  status: 'processing' | 'ready' | 'error' | 'archived';
  ai_processed: boolean;
  ai_confidence?: number;
  ai_description?: string;
  ai_error_code?: string | null;
  ai_error_params?: ApiErrorParams | null;
  ai_unrecognized_type?: string | null;
  ai_started_at?: string | null;
  processing_kind?: 'background_removal' | 'rotate' | null;
  // Set while the item's photo search runs (e.g. after Scan the label).
  photo_search_started_at?: string | null;
  tagging_status: 'pending' | 'tagged';
  tagged_by?: 'auto' | 'manual' | null;
  tagged_at?: string | null;
  wear_count: number;
  last_worn_at?: string;
  last_suggested_at?: string;
  suggestion_count: number;
  acceptance_count: number;
  wears_since_wash: number;
  last_washed_at?: string;
  wash_interval?: number;
  needs_wash: boolean;
  effective_wash_interval: number;
  additional_images: ItemImage[];
  is_archived: boolean;
  archived_at?: string;
  archive_reason?: string;
  created_at: string;
  updated_at: string;
}

export interface RemoveBackgroundQueuedResponse {
  status: 'queued';
  job_id: string;
}

export interface ItemListResponse {
  items: Item[];
  total: number;
  page: number;
  page_size: number;
  has_more: boolean;
}

export interface AnalysisInProgress {
  item_id: string;
  name?: string | null;
  type: string;
  image_url?: string | null;
  started_at: string;
}

export interface AnalysisCompletion {
  item_id: string;
  name?: string | null;
  type: string;
  duration_seconds?: number | null;
  completed_at: string;
}

export interface AnalysisFailure {
  item_id: string;
  name?: string | null;
  type: string;
  error_code?: string | null;
  error_params?: ApiErrorParams | null;
  failed_at?: string | null;
}

export interface TaggingProgress {
  processing: number;
  queued: number;
  analyzing: number;
  failed: number;
  completed: number;
  total: number;
  // Scoped to the run in flight rather than the wardrobe, so an import into a
  // populated wardrobe does not open at 70% and creep.
  batch_total: number;
  batch_completed: number;
  batch_failed: number;
  current: AnalysisInProgress[];
  recent: AnalysisCompletion[];
  failures: AnalysisFailure[];
  avg_duration_seconds?: number | null;
  eta_seconds?: number | null;
  concurrency: number;
}

export interface ItemFilter {
  type?: string;
  subtype?: string;
  colors?: string[];
  status?: string;
  favorite?: boolean;
  needs_wash?: boolean;
  is_archived?: boolean;
  search?: string;
  sort_by?: string;
  sort_order?: 'asc' | 'desc';
  ids?: string;
}

export interface StyleProfile {
  casual: number;
  formal: number;
  sporty: number;
  minimalist: number;
  bold: number;
}

export interface AIEndpoint {
  // Assigned by the server on save; ties the edited copy to the stored endpoint and its key.
  id?: string | null;
  name: string;
  url: string;
  // Blank (null) when this server does not host that kind of model, so it is skipped for it.
  vision_model: string | null;
  text_model: string | null;
  enabled: boolean;
  // Write-only: sent only when the user types a new key ('' removes the saved one).
  api_key?: string;
  has_api_key?: boolean;
  // Saved before endpoints had keys of their own, so the server's AI_API_KEY is still sent.
  uses_server_key?: boolean;
}

export interface Preferences {
  color_favorites: string[];
  color_avoid: string[];
  style_profile: StyleProfile;
  default_occasion: string;
  temperature_unit: 'celsius' | 'fahrenheit';
  temperature_sensitivity: 'low' | 'normal' | 'high';
  cold_threshold: number;
  hot_threshold: number;
  // Where the two temperatures come from; read-only.
  temperature_source?: 'own' | 'location' | 'default';
  // Write-only: true forgets the person's own temperatures so their location's apply again.
  use_location_temperatures?: boolean;
  layering_preference: 'minimal' | 'moderate' | 'heavy';
  avoid_repeat_days: number;
  prefer_underused_items: boolean;
  variety_level: 'low' | 'moderate' | 'high';
  // The country the Shopping list shops in; null uses the app's default.
  shop_country?: string | null;
  ai_endpoints: AIEndpoint[];
  excluded_item_ids: string[];
}

export { CLOTHING_COLORS, CLOTHING_SUBTYPES } from '@/lib/generated/garment-vocabulary';

// Picker order is alphabetical by value. The values come from the generated vocabulary, so the
// labels are not stored here: they are translated from constants.types at render time.
export const CLOTHING_TYPES = [...CLOTHING_TYPE_VALUES].sort().map((value) => ({ value }));

export type ClothingTypeValue = (typeof CLOTHING_TYPE_VALUES)[number];

export type Occasion = (typeof OCCASION_VALUES)[number];

// Pickers offer only these so that the chip row stays short; the backend accepts every value in
// OCCASION_VALUES, and outfits created through the API can carry any of them.
const FEATURED_OCCASION_VALUES = ['casual', 'office', 'formal', 'date', 'sporty', 'outdoor'] as const satisfies readonly Occasion[];

export type FeaturedOccasion = (typeof FEATURED_OCCASION_VALUES)[number];

export const FEATURED_OCCASIONS = FEATURED_OCCASION_VALUES.map((value) => ({ value }));

// Family types
export interface FamilyMember {
  id: string;
  display_name: string;
  email: string;
  avatar_url?: string;
  role: 'admin' | 'member';
  // adult, child or unset (Settings -> About you); a child cannot use Switch person.
  life_stage?: 'adult' | 'child' | null;
  created_at: string;  // When user joined the family
}

export interface PendingInvite {
  id: string;
  email: string;
  created_at: string;  // When invite was sent
  expires_at: string;
}

export interface Family {
  id: string;
  name: string;
  invite_code: string;
  members: FamilyMember[];
  pending_invites: PendingInvite[];
  created_at: string;
}

export interface FamilyCreateResponse {
  id: string;
  name: string;
  invite_code: string;
  role: string;
}

export interface JoinFamilyResponse {
  family_id: string;
  family_name: string;
  role: string;
}

// Multi-image types
export type PhotoView = 'front' | 'back' | 'side' | 'detail' | 'worn_front' | 'worn_back';

export interface PhotoSuggestionImage {
  id: string;
  view: PhotoView;
  confidence: number | null;
  source_url: string | null;
  image_url: string | null;
  medium_url: string | null;
  thumbnail_url: string | null;
}

export interface PhotoSuggestion {
  id: string;
  item_id: string;
  source_url: string | null;
  product_name: string | null;
  quality_issues: string[];
  created_at: string;
  // In the order accepting uses them: the first becomes the main photo.
  images: PhotoSuggestionImage[];
}

export interface PhotoUrls {
  image_url: string | null;
  medium_url: string | null;
  thumbnail_url: string | null;
}

export interface MatchedPhoto extends PhotoUrls {
  id: string;
  view: PhotoView;
  confidence: number | null;
  // Set on options: the product page the photo came from.
  source_url?: string | null;
  product_name?: string | null;
}

export interface MatchingItem extends PhotoUrls {
  id: string;
  // Whose item it is; set where a family's items are offered together (Scan a receipt).
  user_id?: string | null;
  name: string | null;
  type: string;
  primary_color: string | null;
}

export interface SwappedRow {
  suggestion_id: string;
  item: MatchingItem;
  original: PhotoUrls | null;
  photos: MatchedPhoto[];
  product_name: string | null;
  source_url: string | null;
  decided_at: string | null;
}

export interface WaitingRow {
  suggestion_id: string;
  // "options": one photo of each product that might be the item, to choose one of or none.
  kind: 'match' | 'options';
  item: MatchingItem;
  photos: MatchedPhoto[];
  product_name: string | null;
  source_url: string | null;
  created_at: string;
}

export interface SearchHint {
  brand: string | null;
  shop: string | null;
  product_name: string | null;
  product_url: string | null;
  notes: string | null;
  label: PhotoUrls | null;
}

export type NotFoundState = 'failed' | 'declined' | 'not_searched' | 'searching';

export interface NotFoundRow {
  item: MatchingItem;
  state: NotFoundState;
  hint: SearchHint | null;
}

export interface MatchingPage<Row> {
  rows: Row[];
  total: number;
}

export interface MatchingSummary {
  enabled: boolean;
  swapped: number;
  waiting: number;
  not_found: number;
  searching: number;
  shop_sites?: string[];
}

export type MatchingSection = 'swapped' | 'waiting' | 'not-found';

export interface SearchLog {
  log: string | null;
  searched_at: string | null;
}

export interface ItemImage {
  id: string;
  item_id: string;
  image_path: string;
  thumbnail_path?: string;
  medium_path?: string;
  position: number;
  created_at: string;
  image_url: string;
  thumbnail_url?: string;
  medium_url?: string;
}

// Wash tracking types
export interface WashHistoryEntry {
  id: string;
  item_id: string;
  washed_at: string;
  method?: string;
  notes?: string;
  // Who logged it on the owner's behalf (Switch person); null when the owner did.
  logged_by_id?: string | null;
  created_at: string;
}

export interface FamilyRating {
  id: string;
  user_id: string;
  user_display_name: string;
  user_avatar_url: string | null;
  rating: number;
  comment: string | null;
  // Who really gave it when they had switched to user_id; null when user_id did.
  given_by_id?: string | null;
  created_at: string;
}

export interface OutfitItem {
  id: string;
  type: string;
  subtype: string | null;
  name: string | null;
  primary_color: string | null;
  colors: string[];
  image_path: string | null;
  thumbnail_path: string | null;
  image_url: string | null;
  thumbnail_url: string | null;
  layer_type: string | null;
  position: number;
}

export interface WeatherData {
  temperature: number;
  feels_like: number;
  humidity: number;
  precipitation_chance: number;
  precipitation_mm: number;
  wind_speed: number;
  condition: string;
  condition_code: number;
  is_day: boolean;
  uv_index: number;
  timestamp: string;
  // Optional because outfits stored before the forecast range existed lack these keys.
  temp_min?: number | null;
  temp_max?: number | null;
  window_min?: number | null;
  window_max?: number | null;
}

// /weather/current serves the same snapshot outfits store, minus the wearing-window range.
export type CurrentWeather = Omit<WeatherData, 'window_min' | 'window_max'>;

export interface WoreInsteadItem {
  id: string;
  type: string;
  name: string | null;
  thumbnail_path: string | null;
  thumbnail_url: string | null;
}

export interface FeedbackSummary {
  rating: number | null;
  comment: string | null;
  worn_at: string | null;
  actually_worn: boolean | null;
  wore_instead_items: WoreInsteadItem[] | null;
  // Who gave it on the owner's behalf (Switch person); null when the owner did.
  given_by_id?: string | null;
}

export const OUTFIT_STATUSES = [
  'pending',
  'sent',
  'viewed',
  'accepted',
  'rejected',
  'skipped',
  'expired',
] as const;

export type OutfitStatus = (typeof OUTFIT_STATUSES)[number];

export type OutfitSource = 'scheduled' | 'on_demand' | 'manual' | 'pairing' | 'external';

export interface OutfitExtraItem {
  id: string;
  type: string;
  subtype: string | null;
  name: string | null;
  primary_color: string | null;
  colors: string[];
  image_path: string | null;
  thumbnail_path: string | null;
  image_url: string | null;
  thumbnail_url: string | null;
}

// One outfit-rules problem from the backend: SUIT_PIECE_ALONE, OUTSIDE_OCCASION,
// FORMALITY_SPREAD, SEASON_MIX or NO_FOOTWEAR, with the raw values it names.
export interface OutfitWarning {
  code: string;
  params: Record<string, string>;
}

export interface Outfit {
  id: string;
  occasion: string;
  vibe?: string | null;
  scheduled_for: string | null;
  status: OutfitStatus;
  // Who answered on the owner's behalf (Switch person); null when the owner did.
  answered_by_id?: string | null;
  name: string | null;
  replaces_outfit_id: string | null;
  // suggestion, saved, worn or replacement; missing on rows from before it was recorded.
  kind?: string | null;
  // What the outfit rules say about a hand-built or authored outfit (it is saved anyway).
  warnings?: string[];
  // The same as codes with their raw values, for the UI to translate.
  warning_codes?: OutfitWarning[];
  // The day a saved look is put on in the Week view.
  planned_for?: string | null;
  // The matching set (outfit group) this look belongs to.
  group_id?: string | null;
  cloned_from_outfit_id: string | null;
  source: OutfitSource;
  reasoning: string | null;
  style_notes: string | null;
  season: string | null;
  formality: string | null;
  palette: string[] | null;
  notes: string | null;
  highlights: string[] | null;
  weather: WeatherData | null;
  items: OutfitItem[];
  if_cooler?: OutfitExtraItem | null;
  if_warmer?: OutfitExtraItem | null;
  feedback: FeedbackSummary | null;
  family_ratings: FamilyRating[] | null;
  family_rating_average: number | null;
  family_rating_count: number | null;
  is_starter_suggestion: boolean;
  wear_count?: number | null;
  last_worn_at?: string | null;
  created_at: string;
}

export interface SuggestRequest {
  occasion: string;
  vibe?: string;
  weather_override?: {
    temperature: number;
    feels_like?: number;
    humidity: number;
    precipitation_chance: number;
    condition: string;
  };
  exclude_items?: string[];
  include_items?: string[];
  // The day to dress for, today to six days ahead (YYYY-MM-DD); today when left out.
  target_date?: string;
}

// Pairing types
export interface SourceItem {
  id: string;
  type: string;
  subtype: string | null;
  name: string | null;
  primary_color: string | null;
  image_path: string;
  thumbnail_path: string | null;
  image_url: string;
  thumbnail_url: string | null;
}

export interface PairingItem extends OutfitItem {
  image_path: string;
  image_url: string;
}

export interface Pairing
  extends Pick<
    Outfit,
    | 'id'
    | 'occasion'
    | 'status'
    | 'source'
    | 'reasoning'
    | 'style_notes'
    | 'season'
    | 'formality'
    | 'palette'
    | 'notes'
    | 'highlights'
    | 'family_ratings'
    | 'family_rating_average'
    | 'family_rating_count'
    | 'created_at'
  > {
  scheduled_for: string;
  source_item: SourceItem | null;
  items: PairingItem[];
  feedback: Pick<FeedbackSummary, 'rating' | 'comment' | 'worn_at'> | null;
}

export interface GeneratePairingsResponse {
  generated: number;
  pairings: Pairing[];
}
