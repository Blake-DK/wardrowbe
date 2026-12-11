'use client';

import { useState, useEffect, useRef } from 'react';
import Image from 'next/image';
import { useRouter } from 'next/navigation';
import {
  Heart,
  Pencil,
  Trash2,
  Users,
  Wand2,
  X,
  Loader2,
  Calendar,
  Tag,
  Palette,
  Ruler,
  ExternalLink,
  Shirt,
  Sparkles,
  RefreshCw,
  Replace,
  RotateCcw,
  RotateCw,
  Eraser,
  Scissors,
  Undo2,
  ImagePlus,
  Layers,
  Droplets,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Plus,
  Star,
  ImageIcon,
  EyeOff,
  Copy,
  Receipt,
  Recycle,
} from 'lucide-react';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Badge } from '@/components/ui/badge';
import { Textarea } from '@/components/ui/textarea';
import { Switch } from '@/components/ui/switch';
import { Checkbox } from '@/components/ui/checkbox';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Progress } from '@/components/ui/progress';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { SplitPhotoDialog } from '@/components/split-photo-dialog';
import { ApiError } from '@/lib/api';
import { useDescribeError } from '@/lib/errors';
import { usePreferences, useSetItemExcluded } from '@/lib/hooks/use-preferences';
import { invalidatePrimaryImageQueries } from '@/lib/hooks/cache-invalidation';
import { useUpdateItem, useDeleteItem, useRestoreDeletedItems, useReanalyzeItem, useRotateImage, useRemoveBackground, useRestoreOriginal, useReplaceItemImage, useLogWear, useLogWash, useWashHistory, useItemWearStats, useItemWearHistory, useAddItemImage, useDeleteItemImage, useSetPrimaryImage, useMoveItem, tagProcessingLabel } from '@/lib/hooks/use-items';
import { useFamily } from '@/lib/hooks/use-family';
import { useUserProfile } from '@/lib/hooks/use-user';
import { CLOTHING_SUBTYPES, Item } from '@/lib/types';
import {
  useClothingTypes,
  useClothingColors,
  useColorLabel,
  useFitLabel,
  useFormalityLabel,
  useMaterialLabel,
  useOccasionLabel,
  usePatternLabel,
  useSeasonLabel,
  useStyleLabel,
  useSubtypeLabel,
  useTypeLabel,
} from '@/lib/hooks/use-translated-constants';
import { ColorEyedropper } from '@/components/color-eyedropper';
import { ACCEPTED_IMAGE_INPUT } from '@/lib/image-types';
import { GeneratePairingsDialog } from '@/components/generate-pairings-dialog';
import { ItemTagsEditor } from '@/components/item-tags-editor';
import { PhotoSuggestionCard } from '@/components/photo-suggestion-card';
import { FindPhotosOnline, RematchFromLink } from '@/components/rematch-from-link';
import { useTryOnAvailable } from '@/lib/hooks/use-try-on';
import { useOptionalLightbox } from '@/lib/lightbox-context';
import { ItemUsage } from '@/components/item-usage';
import { ReplaceAnalysisDialog } from '@/components/replace-analysis-dialog';
import { ActedBy } from '@/components/acted-by';
import {
  diffTags,
  draftFromTags,
  primaryColorOfItem,
  subtypeAfterTypeChange,
  type ItemEdits,
  type TagDraft,
} from '@/lib/tag-edits';
import { useAiUiEnabled, useFeatures } from '@/lib/hooks/use-features';
import { useUserToday } from '@/lib/hooks/use-user';
import { useLocale, useTranslations } from 'next-intl';
import { formatDate, formatPrice } from '@/lib/utils';
import { PHOTO_BACKGROUND } from '@/lib/colors';
import { OUTFIT_TABS } from '@/lib/outfit-routes';

interface ItemDetailDialogProps {
  item: Item | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

// Images now use signed URLs from backend (item.image_url, item.thumbnail_url)

// The server refuses more (backend app/schemas/item.py).
const MAX_QUANTITY = 99;

interface EditForm {
  name: string;
  type: string;
  subtype: string;
  brand: string;
  size: string;
  article_number: string;
  source_url: string;
  primary_color: string;
  notes: string;
  purchase_date: string;
  purchase_price: string;
  secondhand: boolean;
  favorite: boolean;
  quantity: number;
  wash_interval: number | undefined;
}

// What the API accepts for a price: a non-negative amount with at most two decimals.
// A comma is not accepted: <input type="number"> already turns a typed "12,50" into 12.5.
const PRICE_PATTERN = /^\d{1,8}(\.\d{1,2})?$/;

// The sign-in redirect handles these, as in the global error handler.
function isUnauthorized(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}

function editFormFromItem(item: Item): EditForm {
  return {
    name: item.name || '',
    type: item.type,
    // Pre-fill a rejected AI type as the subtype so picking the nearest
    // supported type doesn't lose what the model actually saw.
    subtype: item.subtype || (item.type === 'unknown' && item.ai_unrecognized_type) || '',
    brand: item.brand || '',
    size: item.tags?.size || '',
    article_number: item.tags?.article_number || '',
    source_url: item.tags?.source_url || '',
    primary_color: primaryColorOfItem(item) || '',
    notes: item.notes || '',
    purchase_date: item.purchase_date || '',
    purchase_price: item.purchase_price ?? '',
    secondhand: item.secondhand ?? false,
    favorite: item.favorite,
    quantity: item.quantity ?? 1,
    wash_interval: item.wash_interval ?? undefined,
  };
}

// The shop's name for an http(s) product link, or null for anything else.
function webSite(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    return /^https?:$/.test(parsed.protocol) ? parsed.hostname.replace(/^www\./, '') : null;
  } catch {
    return null;
  }
}

// Where a pointer is in an element, as percentages of its width and height.
function pointIn(e: React.MouseEvent<HTMLElement>) {
  const box = e.currentTarget.getBoundingClientRect();
  return {
    x: Math.min(100, Math.max(0, ((e.clientX - box.left) / box.width) * 100)),
    y: Math.min(100, Math.max(0, ((e.clientY - box.top) / box.height) * 100)),
  };
}

export function ItemDetailDialog({ item, open, onOpenChange }: ItemDetailDialogProps) {
  const typeLabel = useTypeLabel();
  const t = useTranslations('wardrobe.itemDetail');
  const tc = useTranslations('common');
  const tw = useTranslations('wardrobe');
  const productSite = webSite(item?.tags?.source_url);
  const locale = useLocale();
  const describeError = useDescribeError();
  const router = useRouter();
  const lightbox = useOptionalLightbox();
  const { data: preferences } = usePreferences();
  const setItemExcluded = useSetItemExcluded();
  const neverSuggested = !!item && (preferences?.excluded_item_ids ?? []).includes(item.id);
  const clothingTypes = useClothingTypes();
  const clothingColors = useClothingColors();
  const subtypeLabel = useSubtypeLabel();
  const materialLabel = useMaterialLabel();
  const occasionLabel = useOccasionLabel();
  const formalityLabel = useFormalityLabel();
  const colorLabel = useColorLabel();
  const patternLabel = usePatternLabel();
  const styleLabel = useStyleLabel();
  const seasonLabel = useSeasonLabel();
  const fitLabel = useFitLabel();
  const [isEditing, setIsEditing] = useState(false);
  const [showDeleteConfirm, setShowDeleteConfirm] = useState(false);
  const [showReplaceConfirm, setShowReplaceConfirm] = useState(false);
  const [showPairingsDialog, setShowPairingsDialog] = useState(false);
  // Where the photo is zoomed in, as percentages of its box; null when not zoomed.
  const [zoomAt, setZoomAt] = useState<{ x: number; y: number } | null>(null);
  const [editForm, setEditForm] = useState<EditForm>({
    name: '',
    type: '',
    subtype: '',
    brand: '',
    size: '',
    article_number: '',
    source_url: '',
    primary_color: '',
    notes: '',
    purchase_date: '',
    purchase_price: '',
    secondhand: false,
    favorite: false,
    quantity: 1,
    wash_interval: undefined,
  });
  const [tagDraft, setTagDraft] = useState<TagDraft>(() =>
    draftFromTags(item?.tags ?? { colors: [], style: [], season: [] }, primaryColorOfItem(item)),
  );
  // The item as it was when editing began. Saving compares the form with this, not with the
  // item as it is now: tagging can finish while the form is open, and diffing against the fresh
  // item would send its new tags back as clears and resend untouched fields as edits.
  const [editBase, setEditBase] = useState<Item | null>(item);
  const [showWashHistory, setShowWashHistory] = useState(false);
  const [showSplit, setShowSplit] = useState(false);
  const [showWearHistory, setShowWearHistory] = useState(false);
  const [activeImageIndex, setActiveImageIndex] = useState(0);
  // null means today; a past date logs a wear that was not logged on the day (#289).
  const [wornOn, setWornOn] = useState<string | null>(null);

  const updateItem = useUpdateItem();
  const deleteItem = useDeleteItem();
  const restoreDeleted = useRestoreDeletedItems();
  const moveItem = useMoveItem();
  const { data: family } = useFamily();
  const { data: profile } = useUserProfile();
  // The people this item can be moved to: everyone else in the family.
  const otherMembers = (family?.members ?? []).filter((m) => m.id !== profile?.id);
  const tryOnAvailable = useTryOnAvailable();
  const [moveTo, setMoveTo] = useState<{ id: string; display_name: string } | null>(null);
  const reanalyzeItem = useReanalyzeItem();
  const rotateImage = useRotateImage();
  const removeBackground = useRemoveBackground();
  const restoreOriginal = useRestoreOriginal();
  const replaceImage = useReplaceItemImage();
  const replaceImageInputRef = useRef<HTMLInputElement>(null);
  const { data: features } = useFeatures();
  const aiUiEnabled = useAiUiEnabled();
  const logWear = useLogWear();
  const getUserToday = useUserToday();
  const logWash = useLogWash();
  const { data: washHistory } = useWashHistory(item?.id || '');
  const { data: wearStats } = useItemWearStats(item?.id || '');
  const { data: wearHistory } = useItemWearHistory(item?.id || '', 20);
  const addImage = useAddItemImage();
  const deleteImage = useDeleteItemImage();
  const setPrimary = useSetPrimaryImage();
  const queryClient = useQueryClient();
  const removalStartedFor = useRef<{ id: string; running: boolean } | null>(null);
  const itemId = item?.id;
  const itemStatus = item?.status;
  const itemKind = item?.processing_kind;

  useEffect(() => {
    removalStartedFor.current = null;
  }, [itemId, open]);

  useEffect(() => {
    const removal = removalStartedFor.current;
    if (!itemId || removal?.id !== itemId) return;
    if (itemStatus === 'processing') {
      removal.running = true;
      return;
    }
    if (!removal.running) return;
    removalStartedFor.current = null;
    invalidatePrimaryImageQueries(queryClient, itemId);
    if (itemStatus === 'error' && itemKind === 'background_removal') {
      toast.error(t('actions.backgroundRemoveError'));
    }
  }, [itemId, itemStatus, itemKind, queryClient, t]);

  useEffect(() => {
    setZoomAt(null);
  }, [activeImageIndex, item?.id, item?.image_url]);

  useEffect(() => {
    if (item) {
      setEditForm(editFormFromItem(item));
      setTagDraft(draftFromTags(item.tags, primaryColorOfItem(item)));
      setEditBase(item);
      setIsEditing(false);
      setActiveImageIndex(0);
      setWornOn(null);
    }
  }, [item?.id]);

  if (!item) return null;

  const today = getUserToday();

  // An edited product link must be a web address; the link in the details only opens http(s).
  const sourceUrlInvalid = editForm.source_url.trim() !== '' && !webSite(editForm.source_url.trim());

  const handleSave = async () => {
    const base = editBase ?? item;
    // Only what the person changed since editing began; an untouched field is not sent at all.
    const before: EditForm = { ...editFormFromItem(base), subtype: base.subtype || '' };
    const data: ItemEdits = {};
    if (editForm.name !== before.name) data.name = editForm.name || undefined;
    if (editForm.type !== before.type) data.type = editForm.type;
    const subtype = editForm.subtype.trim();
    // null (not undefined) so clearing the field actually clears it server-side.
    if (subtype !== before.subtype) data.subtype = subtype || null;
    if (editForm.brand !== before.brand) data.brand = editForm.brand || undefined;
    if (editForm.primary_color !== before.primary_color) {
      data.primary_color = editForm.primary_color || undefined;
    }
    if (editForm.notes !== before.notes) data.notes = editForm.notes || undefined;
    // null, not undefined, so clearing these fields actually clears them server-side.
    if (editForm.purchase_date !== before.purchase_date) {
      data.purchase_date = editForm.purchase_date || null;
    }
    const price = editForm.purchase_price.trim();
    if (price !== before.purchase_price) {
      if (price && !PRICE_PATTERN.test(price)) {
        toast.error(t('invalidPrice'));
        return;
      }
      data.purchase_price = price || null;
    }
    if (editForm.secondhand !== before.secondhand) data.secondhand = editForm.secondhand;
    if (editForm.favorite !== before.favorite) data.favorite = editForm.favorite;
    if (editForm.quantity !== before.quantity) data.quantity = editForm.quantity;
    if (editForm.wash_interval !== before.wash_interval) data.wash_interval = editForm.wash_interval;
    const tagChanges = diffTags(
      base.tags,
      tagDraft,
      editForm.primary_color || undefined,
      primaryColorOfItem(base),
    );
    if (sourceUrlInvalid) return;
    for (const key of ['size', 'article_number', 'source_url'] as const) {
      const value = editForm[key].trim();
      if (value !== before[key]) tagChanges[key] = value || null;
    }
    if (Object.keys(tagChanges).length > 0) data.tags = tagChanges;

    if (Object.keys(data).length === 0) {
      setIsEditing(false);
      return;
    }
    try {
      await updateItem.mutateAsync({ id: item.id, data });
      setIsEditing(false);
    } catch (error) {
      console.error('Failed to update item:', error);
      if (isUnauthorized(error)) return;
      toast.error(describeError(error, t('actions.saveError')));
    }
  };

  const handleLogWear = async () => {
    try {
      await logWear.mutateAsync({ id: item.id, worn_at: wornOn ?? undefined });
      toast.success(t('actions.wearLogged'));
    } catch (error) {
      console.error('Failed to log wear:', error);
      toast.error(describeError(error, t('actions.wearLogError')));
    }
  };

  const handleMarkWashed = async () => {
    try {
      await logWash.mutateAsync({ id: item.id });
      toast.success(t('actions.washed'));
    } catch (error) {
      console.error('Failed to log wash:', error);
      toast.error(describeError(error, t('actions.washError')));
    }
  };

  const handleMove = async () => {
    if (!moveTo) return;
    try {
      await moveItem.mutateAsync({ id: item.id, userId: moveTo.id });
      setMoveTo(null);
      onOpenChange(false);
      toast.success(t('actions.moved', { name: moveTo.display_name }));
    } catch (error) {
      console.error('Failed to move item:', error);
      toast.error(t('actions.moveError'));
    }
  };

  const handleDelete = async () => {
    try {
      await deleteItem.mutateAsync(item.id);
      setShowDeleteConfirm(false);
      onOpenChange(false);
      const itemId = item.id;
      toast.success(t('actions.deleted'), {
        description: item.name ? t('actions.deletedWithName', { name: item.name }) : t('actions.deletedFallback'),
        action: {
          label: t('actions.undo'),
          onClick: () =>
            restoreDeleted.mutate([itemId], {
              onSuccess: () => toast.success(t('actions.undone')),
              onError: () => toast.error(t('actions.undoError')),
            }),
        },
      });
    } catch (error) {
      console.error('Failed to delete item:', error);
      toast.error(t('actions.deleteError'), {
        description: t('actions.deleteErrorDescription'),
      });
    }
  };

  const handleToggleNeverSuggest = async (excluded: boolean) => {
    try {
      await setItemExcluded.mutateAsync({ itemId: item.id, excluded });
    } catch (error) {
      console.error('Failed to update never-suggest flag:', error);
      if (!isUnauthorized(error)) toast.error(t('neverSuggest.error'));
    }
  };

  const handleToggleFavorite = async () => {
    try {
      await updateItem.mutateAsync({
        id: item.id,
        data: { favorite: !item.favorite },
      });
    } catch (error) {
      console.error('Failed to toggle favorite:', error);
      if (!isUnauthorized(error)) toast.error(t('actions.saveError'));
    }
  };

  const handleReanalyze = async (replace = false) => {
    try {
      const result = await reanalyzeItem.mutateAsync({ id: item.id, replace });
      if (result.status === 'cooldown' && result.retry_after_seconds) {
        toast.info(tw('ai.retryCooldown', { seconds: result.retry_after_seconds }));
      } else if (replace && result.status === 'already_queued') {
        toast.info(t('replaceAnalysis.alreadyQueued'));
      }
      // Otherwise status will update to 'processing' and UI will reflect it
    } catch (error) {
      console.error('Failed to trigger re-analysis:', error);
    }
  };

  const handleRotate = async (direction: 'cw' | 'ccw') => {
    try {
      await rotateImage.mutateAsync({ id: item.id, direction });
      toast.success(t('actions.imageRotated'));
    } catch (error) {
      console.error('Failed to rotate image:', error);
      toast.error(t('actions.imageRotateError'));
    }
  };

  const handleRemoveBackground = async () => {
    removalStartedFor.current = { id: item.id, running: false };
    try {
      await removeBackground.mutateAsync({ id: item.id });
      toast.success(tw('ai.removeBackgroundQueued'));
    } catch (error) {
      removalStartedFor.current = null;
      console.error('Failed to remove background:', error);
      toast.error(describeError(error, t('actions.backgroundRemoveError')));
    }
  };

  const handleRestoreOriginal = async () => {
    try {
      await restoreOriginal.mutateAsync(item.id);
      toast.success(t('actions.originalRestored'));
    } catch (error) {
      console.error('Failed to restore original image:', error);
      toast.error(t('actions.originalRestoreError'));
    }
  };

  const handleReplaceImage = async (file: File) => {
    try {
      await replaceImage.mutateAsync({ itemId: item.id, file });
      setActiveImageIndex(0);
      toast.success(t('actions.imageReplaced'));
    } catch (error) {
      console.error('Failed to replace image:', error);
      toast.error(describeError(error, t('actions.imageReplaceError')));
    }
  };

  const isAnalyzing = reanalyzeItem.isPending || item.status === 'processing';
  const processingLabel = item.status === 'processing' ? tagProcessingLabel(item) : null;

  // Use signed URL from backend for better quality in detail view
  const imageUrl = item.image_url || item.image_path;
  const colorInfo = clothingColors.find((c) => c.value === item.primary_color);
  const typeInfo = clothingTypes.find((type) => type.value === item.type);
  const unrecognizedType = item.type === 'unknown' ? item.ai_unrecognized_type : null;
  const subtypeSuggestions = CLOTHING_SUBTYPES[editForm.type] ?? [];

  // AI-generated tags
  const tags = item.tags || {};
  const hasAiTags = !!(tags.colors?.length || tags.pattern || tags.material ||
                   tags.style?.length || tags.season?.length || tags.formality || tags.fit);

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent
          className="sm:max-w-2xl max-h-[90vh] flex flex-col p-0 overflow-hidden [&>button]:hidden"
          // The full-size viewer sits outside the dialog: using it must not close the item.
          onInteractOutside={(event) => {
            const target = event.target as Element | null;
            if (lightbox?.visible || target?.closest?.('.yarl__root')) event.preventDefault();
          }}
          onEscapeKeyDown={(event) => {
            if (lightbox?.visible) event.preventDefault();
          }}
        >
          {/* Header - sticky */}
          <DialogHeader className="flex flex-col gap-2 space-y-0 p-4 border-b flex-shrink-0 text-left">
            {/* The name has a line of its own under the actions, so it is always shown in full:
                beside a dozen action buttons it was cut down to a few letters. */}
            <DialogTitle className="text-xl break-words">
              {item.name || (typeInfo ? typeInfo.label : item.type)}
            </DialogTitle>
            {/* The action row scrolls sideways once it stops fitting, because
                the dialog clips its own overflow: without this the buttons
                push the close control past the right edge on a phone and it
                cannot be reached at all. */}
            {/* Actions and close share the top row; close stays at its end, outside the
                scrolling part, so it is always reachable. */}
            <div className="order-first flex items-center gap-1">
              <div className="flex-1 min-w-0 overflow-x-auto overscroll-x-contain [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
                <div className="flex w-max ml-auto items-center gap-1">
                  <Button
                    variant="ghost"
                    size="icon"
                    onClick={handleToggleFavorite}
                    disabled={updateItem.isPending}
                    title={t('titles.toggleFavorite')}
                    aria-label={t('titles.toggleFavorite')}
                  >
                    <Heart
                      className={`h-5 w-5 ${
                        item.favorite ? 'fill-red-500 text-red-500' : 'text-muted-foreground'
                      }`}
                    />
                  </Button>
                  {aiUiEnabled && (
                    <>
                      <Button
                        variant="ghost"
                        size="icon"
                        onClick={() => setShowPairingsDialog(true)}
                        disabled={item.status !== 'ready'}
                        title={t('titles.findMatchingOutfits')}
                        aria-label={t('titles.findMatchingOutfits')}
                      >
                        <Layers className="h-5 w-5" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        onClick={() => {
                          onOpenChange(false);
                          router.push(`${OUTFIT_TABS.plan}?item=${item.id}`);
                        }}
                        disabled={item.status !== 'ready'}
                        title={t('titles.suggestOutfit')}
                        aria-label={t('titles.suggestOutfit')}
                      >
                        <Sparkles className="h-5 w-5 text-primary" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        onClick={() => handleReanalyze()}
                        disabled={isAnalyzing}
                        title={isAnalyzing ? t('titles.analysisInProgress') : t('titles.reanalyzeWithAI')}
                        aria-label={isAnalyzing ? t('titles.analysisInProgress') : t('titles.reanalyzeWithAI')}
                      >
                        <RefreshCw
                          className={`h-5 w-5 ${isAnalyzing ? 'animate-spin text-primary' : ''}`}
                        />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        onClick={() => setShowReplaceConfirm(true)}
                        disabled={isAnalyzing}
                        title={t('titles.reanalyzeAndReplace')}
                      >
                        <Replace className="h-5 w-5" />
                      </Button>
                    </>
                  )}
                  <Button
                    variant="ghost"
                    size="icon"
                    onClick={() => handleRotate('ccw')}
                    disabled={rotateImage.isPending}
                    title={t('titles.rotateLeft')}
                    aria-label={t('titles.rotateLeft')}
                  >
                    {rotateImage.isPending ? (
                      <Loader2 className="h-5 w-5 animate-spin" />
                    ) : (
                      <RotateCcw className="h-5 w-5" />
                    )}
                  </Button>
                  <Button
                    variant="ghost"
                    size="icon"
                    onClick={() => handleRotate('cw')}
                    disabled={rotateImage.isPending}
                    title={t('titles.rotateRight')}
                    aria-label={t('titles.rotateRight')}
                  >
                    {rotateImage.isPending ? (
                      <Loader2 className="h-5 w-5 animate-spin" />
                    ) : (
                      <RotateCw className="h-5 w-5" />
                    )}
                  </Button>
                  {features?.background_removal && (
                    <Button
                      variant="ghost"
                      size="icon"
                      onClick={handleRemoveBackground}
                      disabled={
                        removeBackground.isPending || !item.image_url || item.status === 'processing'
                      }
                      title={t('titles.removeBackground')}
                      aria-label={t('titles.removeBackground')}
                    >
                      {removeBackground.isPending ? (
                        <Loader2 className="h-5 w-5 animate-spin" />
                      ) : (
                        <Eraser className="h-5 w-5" />
                      )}
                    </Button>
                  )}
                  {item.original_image_path && (
                    <Button
                      variant="ghost"
                      size="icon"
                      onClick={handleRestoreOriginal}
                      disabled={restoreOriginal.isPending}
                      title={t('titles.undoBackgroundRemoval')}
                      aria-label={t('titles.undoBackgroundRemoval')}
                    >
                      {restoreOriginal.isPending ? (
                        <Loader2 className="h-5 w-5 animate-spin" />
                      ) : (
                        <Undo2 className="h-5 w-5" />
                      )}
                    </Button>
                  )}
                  <Button
                    variant="ghost"
                    size="icon"
                    onClick={() => replaceImageInputRef.current?.click()}
                    disabled={replaceImage.isPending}
                    title={t('titles.replaceImage')}
                    aria-label={t('titles.replaceImage')}
                  >
                    {replaceImage.isPending ? (
                      <Loader2 className="h-5 w-5 animate-spin" />
                    ) : (
                      <ImagePlus className="h-5 w-5" />
                    )}
                  </Button>
                  {item.image_url && (
                    <Button
                      variant="ghost"
                      size="icon"
                      onClick={() => setShowSplit(true)}
                      title={t('titles.splitPhoto')}
                      aria-label={t('titles.splitPhoto')}
                    >
                      <Scissors className="h-5 w-5" />
                    </Button>
                  )}
                  <input
                    ref={replaceImageInputRef}
                    type="file"
                    accept={ACCEPTED_IMAGE_INPUT}
                    className="hidden"
                    onChange={(e) => {
                      const file = e.target.files?.[0];
                      if (file) {
                        handleReplaceImage(file);
                      }
                      e.target.value = '';
                    }}
                  />
                  <Button
                    variant={isEditing ? 'default' : 'ghost'}
                    size="icon"
                    onClick={() => {
                      // Re-read the item on entering edit mode: tagging can finish while the
                      // dialog is open (same id, so the effect above doesn't re-run).
                      if (!isEditing) {
                        setEditForm(editFormFromItem(item));
                        setTagDraft(draftFromTags(item.tags, primaryColorOfItem(item)));
                        setEditBase(item);
                      }
                      setIsEditing(!isEditing);
                    }}
                    title={t('actions.editItem')}
                    aria-label={t('actions.editItem')}
                    aria-pressed={isEditing}
                  >
                    <Pencil className="h-5 w-5" />
                  </Button>
                </div>
              </div>
              <Button
                variant="ghost"
                size="icon"
                onClick={() => onOpenChange(false)}
                className="rounded-full flex-shrink-0"
                title={tc('close')}
                aria-label={tc('close')}
              >
                <X className="h-5 w-5" />
              </Button>
            </div>
          </DialogHeader>

          {/* Scrollable content */}
          <div className="flex-1 overflow-y-auto overscroll-contain p-6 pt-4">
            <div className="space-y-6 [&>*]:min-w-0">
            {/* Image Gallery: on top, details below */}
            <div className="space-y-2">
              {/* Photos keep their shape; the space around them takes the photo background colour, in dark mode too. */}
              <div className="relative aspect-square sm:aspect-auto sm:h-96 bg-tile rounded-lg overflow-hidden" style={{ backgroundColor: PHOTO_BACKGROUND }}>
                {(() => {
                  const allImages = [
                    { url: imageUrl, id: 'primary' },
                    ...(item.additional_images || []).map((img) => ({ url: img.image_url, id: img.id })),
                  ];
                  const currentImage = allImages[activeImageIndex] || allImages[0];
                  return (
                    <>
                      <Image
                        key={currentImage.id}
                        src={currentImage.url}
                        alt={item.name || typeLabel(item.type)}
                        fill
                        className="object-contain transition-transform duration-200"
                        // A larger copy while zoomed, so details stay sharp.
                        sizes={zoomAt ? '250vw' : '(max-width: 640px) 100vw, 50vw'}
                        style={
                          zoomAt
                            ? { transform: 'scale(2.5)', transformOrigin: `${zoomAt.x}% ${zoomAt.y}%` }
                            : undefined
                        }
                      />
                      {/* Under the arrows: a tap zooms in on that spot, moving pans, a tap zooms out. */}
                      <button
                        type="button"
                        className={`absolute inset-0 ${zoomAt ? 'cursor-zoom-out touch-none' : 'cursor-zoom-in'}`}
                        onClick={(e) => setZoomAt((z) => (z ? null : pointIn(e)))}
                        onPointerMove={(e) => zoomAt && setZoomAt(pointIn(e))}
                        aria-label={zoomAt ? t('photoZoom.out') : t('photoZoom.in')}
                        aria-pressed={!!zoomAt}
                      />
                      {allImages.length > 1 && (
                        <>
                          <button
                            className="absolute left-1 top-1/2 -translate-y-1/2 bg-black/50 text-white rounded-full p-1 hover:bg-black/70"
                            onClick={() => setActiveImageIndex((i) => (i - 1 + allImages.length) % allImages.length)}
                            aria-label={t('titles.previousImage')}
                          >
                            <ChevronLeft className="h-4 w-4" />
                          </button>
                          <button
                            className="absolute right-1 top-1/2 -translate-y-1/2 bg-black/50 text-white rounded-full p-1 hover:bg-black/70"
                            onClick={() => setActiveImageIndex((i) => (i + 1) % allImages.length)}
                            aria-label={t('titles.nextImage')}
                          >
                            <ChevronRight className="h-4 w-4" />
                          </button>
                          <div className="absolute bottom-2 left-1/2 -translate-x-1/2 flex gap-1">
                            {allImages.map((_, idx) => (
                              <button
                                key={idx}
                                className={`w-1.5 h-1.5 rounded-full ${idx === activeImageIndex ? 'bg-white' : 'bg-white/50'}`}
                                onClick={() => setActiveImageIndex(idx)}
                              />
                            ))}
                          </div>
                        </>
                      )}
                    </>
                  );
                })()}
                {isAnalyzing && (
                  <div className="absolute inset-0 bg-black/60 flex flex-col items-center justify-center gap-2">
                    <Loader2 className="h-8 w-8 text-white animate-spin" />
                    <span className="text-white text-sm font-medium">
                      {processingLabel === 'removing_background'
                        ? tw('ai.removingBackground')
                        : processingLabel === 'rotating'
                          ? tw('ai.rotating')
                          : t('view.aiAnalyzing')}
                    </span>
                  </div>
                )}
              </div>
              {/* Thumbnail strip */}
              {(item.additional_images?.length > 0 || isEditing) && (
                <div className="flex gap-1.5 overflow-x-auto">
                  <button
                    className={`relative w-16 h-16 rounded border-2 overflow-hidden flex-shrink-0 ${activeImageIndex === 0 ? 'border-primary' : 'border-transparent'}`}
                    onClick={() => setActiveImageIndex(0)}
                  >
                    <Image src={imageUrl} alt={t('view.primaryImage')} fill className="object-cover" sizes="64px" />
                  </button>
                  {(item.additional_images || []).map((img, idx) => (
                    <div key={img.id} className="relative flex-shrink-0">
                      <button
                        className={`relative w-16 h-16 rounded border-2 overflow-hidden ${activeImageIndex === idx + 1 ? 'border-primary' : 'border-transparent'}`}
                        onClick={() => setActiveImageIndex(idx + 1)}
                      >
                        <Image src={img.thumbnail_url || img.image_url} alt="" fill className="object-cover" sizes="64px" />
                      </button>
                    </div>
                  ))}
                  {isEditing && (item.additional_images?.length || 0) < 4 && (
                    <label
                      className="w-16 h-16 rounded border-2 border-dashed border-muted-foreground/30 flex items-center justify-center cursor-pointer hover:border-primary/50 flex-shrink-0"
                    >
                      {addImage.isPending ? (
                        <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
                      ) : (
                        <Plus className="h-4 w-4 text-muted-foreground" />
                      )}
                      <input
                        type="file"
                        accept={ACCEPTED_IMAGE_INPUT}
                        className="hidden"
                        onChange={(e) => {
                          const file = e.target.files?.[0];
                          if (file) {
                            addImage.mutate({ itemId: item.id, file });
                          }
                          e.target.value = '';
                        }}
                      />
                    </label>
                  )}
                </div>
              )}
              {isEditing && activeImageIndex > 0 && item.additional_images?.[activeImageIndex - 1] && (
                <div className="flex flex-wrap gap-2">
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={setPrimary.isPending}
                    onClick={() => {
                      const img = item.additional_images[activeImageIndex - 1];
                      setPrimary.mutate({ itemId: item.id, imageId: img.id });
                      setActiveImageIndex(0);
                    }}
                  >
                    <Star className="h-4 w-4 mr-1.5" />
                    {t('actions.makeMainPhoto')}
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    className="text-destructive hover:text-destructive"
                    disabled={deleteImage.isPending}
                    onClick={() => {
                      const img = item.additional_images[activeImageIndex - 1];
                      deleteImage.mutate({ itemId: item.id, imageId: img.id });
                      setActiveImageIndex((i) => i - 1);
                    }}
                  >
                    <X className="h-4 w-4 mr-1.5" />
                    {t('actions.deletePhoto')}
                  </Button>
                </div>
              )}
              {isEditing && activeImageIndex === 0 && (item.additional_images?.length || 0) > 0 && (
                <p className="text-xs text-muted-foreground">{t('mainPhotoHint')}</p>
              )}
              {!isEditing && (
                <PhotoSuggestionCard
                  itemId={item.id}
                  currentImageUrl={imageUrl}
                  enabled={!!features?.photo_search}
                  onAccepted={() => {
                    setActiveImageIndex(0);
                  }}
                />
              )}
              {!isEditing && features?.photo_search && (
                <div className="flex flex-wrap items-start gap-1">
                  <FindPhotosOnline itemId={item.id} />
                  <RematchFromLink itemId={item.id} />
                </div>
              )}
            </div>

            {/* Details */}
            <div className="space-y-4">
              {isEditing ? (
                // Edit form: two columns from sm up, long fields across both
                <div className="grid gap-3 sm:grid-cols-2 [&>*]:min-w-0">
                  <div className="space-y-2">
                    <Label>{t('name')}</Label>
                    <Input
                      value={editForm.name}
                      onChange={(e) => setEditForm({ ...editForm, name: e.target.value })}
                      placeholder={t('placeholders.itemName')}
                    />
                  </div>
                  <div className="space-y-2">
                    <Label>{t('type')}</Label>
                    {unrecognizedType && (
                      <p className="text-xs text-amber-600 dark:text-amber-500">
                        {t('unrecognizedType', { value: unrecognizedType })}
                      </p>
                    )}
                    <Select
                      value={editForm.type}
                      onValueChange={(v) =>
                        setEditForm({ ...editForm, type: v, subtype: subtypeAfterTypeChange(v, editForm.subtype) })
                      }
                    >
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {clothingTypes.map((ct) => (
                          <SelectItem key={ct.value} value={ct.value}>
                            {ct.label}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="item-subtype">{t('subtype')}</Label>
                    <Input
                      id="item-subtype"
                      list="item-subtype-suggestions"
                      maxLength={50}
                      value={editForm.subtype}
                      onChange={(e) => setEditForm({ ...editForm, subtype: e.target.value })}
                      placeholder={t('placeholders.subtype')}
                    />
                    <datalist id="item-subtype-suggestions">
                      {subtypeSuggestions.map((st) => (
                        <option key={st} value={st}>{subtypeLabel(st)}</option>
                      ))}
                    </datalist>
                  </div>
                  <div className="space-y-2">
                    <Label>{t('brand')}</Label>
                    <Input
                      value={editForm.brand}
                      onChange={(e) => setEditForm({ ...editForm, brand: e.target.value })}
                      placeholder={t('placeholders.brandName')}
                    />
                  </div>
                  <div className="grid grid-cols-2 gap-3">
                    <div className="space-y-2">
                      <Label htmlFor="item-size">{t('size')}</Label>
                      <Input
                        id="item-size"
                        maxLength={32}
                        value={editForm.size}
                        onChange={(e) => setEditForm({ ...editForm, size: e.target.value })}
                      />
                    </div>
                    <div className="space-y-2">
                      <Label htmlFor="item-article-number">{t('articleNumber')}</Label>
                      <Input
                        id="item-article-number"
                        maxLength={100}
                        value={editForm.article_number}
                        onChange={(e) =>
                          setEditForm({ ...editForm, article_number: e.target.value })
                        }
                      />
                    </div>
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="item-quantity">{t('quantity')}</Label>
                    <Input
                      id="item-quantity"
                      type="number"
                      inputMode="numeric"
                      min={1}
                      max={MAX_QUANTITY}
                      className="w-24"
                      value={editForm.quantity}
                      onChange={(e) => {
                        const n = parseInt(e.target.value, 10);
                        const quantity = Number.isNaN(n) ? 1 : Math.min(MAX_QUANTITY, Math.max(1, n));
                        setEditForm({ ...editForm, quantity });
                      }}
                    />
                    <p className="text-xs text-muted-foreground">{t('quantityHint')}</p>
                  </div>
                  <div className="space-y-2 sm:col-span-2">
                    <Label htmlFor="item-source-url">{t('productLink')}</Label>
                    <Input
                      id="item-source-url"
                      type="url"
                      inputMode="url"
                      maxLength={500}
                      placeholder="https://"
                      value={editForm.source_url}
                      aria-invalid={sourceUrlInvalid}
                      onChange={(e) => setEditForm({ ...editForm, source_url: e.target.value })}
                    />
                    {sourceUrlInvalid && (
                      <p className="text-xs text-destructive">{t('productLinkInvalid')}</p>
                    )}
                  </div>
                  <div className="space-y-2">
                    <Label>{t('primaryColor')}</Label>
                    <div className="flex gap-2">
                      <Select
                        value={editForm.primary_color}
                        onValueChange={(v) => setEditForm({ ...editForm, primary_color: v })}
                      >
                        <SelectTrigger className="flex-1">
                          <SelectValue placeholder={t('placeholders.selectColor')} />
                        </SelectTrigger>
                        <SelectContent>
                          {clothingColors.map((c) => (
                            <SelectItem key={c.value} value={c.value}>
                              <div className="flex items-center gap-2">
                                <div
                                  className="w-3 h-3 rounded-full border"
                                  style={{ backgroundColor: c.hex }}
                                />
                                {c.name}
                              </div>
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                      <ColorEyedropper
                        imageUrl={imageUrl}
                        onColorSelect={(color) => setEditForm({ ...editForm, primary_color: color })}
                      />
                    </div>
                  </div>
                  <div className="space-y-2 sm:col-span-2">
                    <Label>{t('notes')}</Label>
                    <Textarea
                      value={editForm.notes}
                      onChange={(e) => setEditForm({ ...editForm, notes: e.target.value })}
                      placeholder={t('placeholders.additionalNotes')}
                      rows={3}
                    />
                  </div>
                  <div className="grid grid-cols-2 gap-3">
                    <div className="space-y-2">
                      <Label htmlFor="item-purchase-date">{t('purchaseDate')}</Label>
                      <Input
                        id="item-purchase-date"
                        type="date"
                        value={editForm.purchase_date}
                        onChange={(e) => setEditForm({ ...editForm, purchase_date: e.target.value })}
                      />
                    </div>
                    <div className="space-y-2">
                      <Label htmlFor="item-purchase-price">{t('purchasePrice')}</Label>
                      <Input
                        id="item-purchase-price"
                        type="number"
                        inputMode="decimal"
                        min={0}
                        step="0.01"
                        value={editForm.purchase_price}
                        onChange={(e) => setEditForm({ ...editForm, purchase_price: e.target.value })}
                        placeholder="0.00"
                      />
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <Checkbox
                      id="item-secondhand"
                      checked={editForm.secondhand}
                      onCheckedChange={(checked) =>
                        setEditForm({ ...editForm, secondhand: checked === true })
                      }
                    />
                    <Label htmlFor="item-secondhand" className="font-normal">
                      {t('secondhand')}
                    </Label>
                  </div>
                  <div className="space-y-2">
                    <Label>{t('washInterval')} ({t('view.wears')})</Label>
                    <Input
                      type="number"
                      min={1}
                      max={100}
                      value={editForm.wash_interval ?? ''}
                      onChange={(e) => setEditForm({ ...editForm, wash_interval: e.target.value ? parseInt(e.target.value) : undefined })}
                      placeholder={t('placeholders.washIntervalDefault', { count: item.effective_wash_interval })}
                    />
                    <p className="text-xs text-muted-foreground">
                      {t('view.washIntervalHint')}
                    </p>
                  </div>
                  <div className="sm:col-span-2">
                    <ItemTagsEditor
                      draft={tagDraft}
                      onChange={setTagDraft}
                      primaryColor={editForm.primary_color || undefined}
                    />
                  </div>
                  <div className="flex gap-2 pt-2 sm:col-span-2">
                    <Button
                      variant="outline"
                      className="flex-1"
                      onClick={() => setIsEditing(false)}
                    >
                      {tc('cancel')}
                    </Button>
                    <Button
                      className="flex-1"
                      onClick={handleSave}
                      disabled={updateItem.isPending || sourceUrlInvalid}
                    >
                      {updateItem.isPending ? (
                        <Loader2 className="h-4 w-4 animate-spin mr-2" />
                      ) : null}
                      {tc('save')}
                    </Button>
                  </div>
                </div>
              ) : (
                // View mode
                <div className="space-y-4">
                  {/* Basic info */}
                  <div className="space-y-2">
                    <div className="flex items-center gap-2 text-sm">
                      <Shirt className="h-4 w-4 text-muted-foreground" />
                      <span className="font-medium">{typeInfo ? typeInfo.label : item.type}</span>
                      {item.subtype && (
                        <span className="text-muted-foreground">• {subtypeLabel(item.subtype)}</span>
                      )}
                    </div>
                    {unrecognizedType && (
                      <p className="text-xs text-amber-600 dark:text-amber-500">
                        {t('unrecognizedType', { value: unrecognizedType })}
                      </p>
                    )}
                    {item.brand && (
                      <div className="flex items-center gap-2 text-sm">
                        <Tag className="h-4 w-4 text-muted-foreground" />
                        <span>{item.brand}</span>
                      </div>
                    )}
                    {(item.quantity ?? 1) > 1 && (
                      <div className="flex items-center gap-2 text-sm">
                        <Copy className="h-4 w-4 text-muted-foreground" />
                        <span>{t('view.quantity', { count: item.quantity ?? 1 })}</span>
                      </div>
                    )}
                    {(item.tags?.size || item.tags?.article_number) && (
                      <div className="flex items-center gap-2 text-sm">
                        <Ruler className="h-4 w-4 text-muted-foreground" />
                        <span>
                          {[
                            item.tags.size && t('view.size', { size: item.tags.size }),
                            item.tags.article_number &&
                              t('view.articleNumber', { number: item.tags.article_number }),
                          ]
                            .filter(Boolean)
                            .join(' · ')}
                        </span>
                      </div>
                    )}
                    {(item.purchase_date || item.purchase_price != null) && (
                      <div className="flex items-center gap-2 text-sm">
                        <Receipt className="h-4 w-4 text-muted-foreground" />
                        <span>
                          {[
                            item.purchase_date &&
                              t('view.purchasedOn', { date: formatDate(item.purchase_date, locale) }),
                            item.purchase_price != null &&
                              t('view.purchasePrice', { price: formatPrice(item.purchase_price, locale) }),
                          ]
                            .filter(Boolean)
                            .join(' · ')}
                        </span>
                      </div>
                    )}
                    {item.secondhand && (
                      <div className="flex items-center gap-2 text-sm">
                        <Recycle className="h-4 w-4 text-muted-foreground" />
                        <span>{t('view.secondhand')}</span>
                      </div>
                    )}
                    {colorInfo && (
                      <div className="flex items-center gap-2 text-sm">
                        <Palette className="h-4 w-4 text-muted-foreground" />
                        <div
                          className="w-4 h-4 rounded-full border"
                          style={{ backgroundColor: colorInfo.hex }}
                        />
                        <span>{colorInfo.name}</span>
                      </div>
                    )}
                    {item.wear_count > 0 && (
                      <div className="flex items-center gap-2 text-sm">
                        <Calendar className="h-4 w-4 text-muted-foreground" />
                        <span>
                          {t('view.wornCount', { count: item.wear_count })}
                          {item.last_worn_at && (
                            <span className="text-muted-foreground">
                              {' '}{t('view.lastWornDate', { date: formatDate(item.last_worn_at, locale) })}
                            </span>
                          )}
                        </span>
                      </div>
                    )}
                  </div>

                  <div className="flex items-start justify-between gap-4 pt-2 border-t">
                    <div className="space-y-0.5">
                      <Label htmlFor="never-suggest" className="flex items-center gap-2 text-sm font-medium">
                        <EyeOff className="h-4 w-4 text-muted-foreground" />
                        {t('neverSuggest.label')}
                      </Label>
                      <p className="text-xs text-muted-foreground">{t('neverSuggest.helper')}</p>
                    </div>
                    <Switch
                      id="never-suggest"
                      checked={neverSuggested}
                      disabled={setItemExcluded.isPending}
                      onCheckedChange={handleToggleNeverSuggest}
                    />
                  </div>

                  {/* Wash Status */}
                  <div className="space-y-2 pt-2 border-t">
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2 text-sm font-medium">
                        <Droplets className={`h-4 w-4 ${item.needs_wash ? 'text-amber-500' : 'text-muted-foreground'}`} />
                        {t('view.washStatus')}
                      </div>
                      <div className="flex flex-wrap justify-end gap-2">
                        <Input
                          type="date"
                          aria-label={t('actions.wornOn')}
                          className="h-7 w-auto px-2 py-0 text-xs"
                          value={wornOn ?? today}
                          max={today}
                          onChange={(e) => setWornOn(e.target.value && e.target.value !== today ? e.target.value : null)}
                        />
                        <Button
                          variant="outline"
                          size="sm"
                          className="h-7 text-xs"
                          onClick={handleLogWear}
                          disabled={logWear.isPending}
                        >
                          {logWear.isPending ? (
                            <Loader2 className="h-3 w-3 animate-spin mr-1" />
                          ) : (
                            <Shirt className="h-3 w-3 mr-1" />
                          )}
                          {t('actions.logWear')}
                        </Button>
                        <Button
                          variant="outline"
                          size="sm"
                          className="h-7 text-xs"
                          onClick={handleMarkWashed}
                          disabled={logWash.isPending}
                        >
                          {logWash.isPending ? (
                            <Loader2 className="h-3 w-3 animate-spin mr-1" />
                          ) : (
                            <Droplets className="h-3 w-3 mr-1" />
                          )}
                          {t('actions.markWashed')}
                        </Button>
                      </div>
                    </div>
                    <div className="space-y-1.5">
                      <div className="flex justify-between text-xs text-muted-foreground">
                        <span>{t('view.wearsSinceWash', { current: item.wears_since_wash, max: item.effective_wash_interval })}</span>
                        {item.needs_wash && (
                          <span className="text-amber-500 font-medium">{t('view.needsWashing')}</span>
                        )}
                      </div>
                      <Progress
                        value={Math.min((item.wears_since_wash / item.effective_wash_interval) * 100, 100)}
                        className={`h-2 ${item.needs_wash ? '[&>div]:bg-amber-500' : ''}`}
                      />
                      {item.last_washed_at && (
                        <p className="text-xs text-muted-foreground">
                          {t('view.lastWashed', { date: formatDate(item.last_washed_at, locale) })}
                        </p>
                      )}
                    </div>

                    {/* Wash History */}
                    {washHistory && washHistory.length > 0 && (
                      <Collapsible open={showWashHistory} onOpenChange={setShowWashHistory}>
                        <CollapsibleTrigger className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground transition-colors">
                          <ChevronDown className={`h-3 w-3 transition-transform ${showWashHistory ? 'rotate-180' : ''}`} />
                          {t('view.washHistory', { count: washHistory.length })}
                        </CollapsibleTrigger>
                        <CollapsibleContent className="mt-1.5 space-y-1">
                          {washHistory.map((wash) => (
                            <div key={wash.id} className="text-xs text-muted-foreground flex items-center gap-2">
                              <span>{formatDate(wash.washed_at, locale)}</span>
                              {wash.method && <Badge variant="outline" className="text-[10px] h-4">{wash.method}</Badge>}
                              {wash.notes && <span className="truncate">{wash.notes}</span>}
                              <ActedBy id={wash.logged_by_id} kind="logged" />
                            </div>
                          ))}
                        </CollapsibleContent>
                      </Collapsible>
                    )}
                  </div>

                  {/* Wear History */}
                  {item.wear_count > 0 && wearStats && (
                    <div className="space-y-2 pt-2 border-t">
                      <div className="flex items-center gap-2 text-sm font-medium">
                        <Calendar className="h-4 w-4 text-muted-foreground" />
                        {t('view.wearHistory')}
                      </div>
                      <div className="grid grid-cols-2 gap-2 text-xs">
                        <div className="bg-muted/50 rounded-md p-2">
                          <p className="text-muted-foreground">{t('view.totalWears')}</p>
                          <p className="font-medium text-sm">{wearStats.total_wears}</p>
                        </div>
                        <div className="bg-muted/50 rounded-md p-2">
                          <p className="text-muted-foreground">{t('view.lastWorn')}</p>
                          <p className="font-medium text-sm">
                            {wearStats.days_since_last_worn === null
                              ? t('view.never')
                              : wearStats.days_since_last_worn === 0
                              ? t('view.today')
                              : t('view.daysAgo', { count: wearStats.days_since_last_worn })}
                          </p>
                        </div>
                        <div className="bg-muted/50 rounded-md p-2">
                          <p className="text-muted-foreground">{t('view.avgPerMonth')}</p>
                          <p className="font-medium text-sm">{wearStats.average_wears_per_month}</p>
                        </div>
                        {wearStats.most_common_occasion && (
                          <div className="bg-muted/50 rounded-md p-2">
                            <p className="text-muted-foreground">{t('view.usualOccasion')}</p>
                            <p className="font-medium text-sm">{occasionLabel(wearStats.most_common_occasion)}</p>
                          </div>
                        )}
                      </div>

                      {/* Mini bar chart - wear by month */}
                      {Object.keys(wearStats.wear_by_month).length > 0 && (
                        <div className="space-y-1">
                          <p className="text-xs text-muted-foreground">{t('view.last6Months')}</p>
                          <div className="flex items-end gap-1 h-12">
                            {Object.entries(wearStats.wear_by_month).map(([month, count]) => {
                              const maxCount = Math.max(...Object.values(wearStats.wear_by_month), 1);
                              const height = (count / maxCount) * 100;
                              return (
                                <div key={month} className="flex-1 flex flex-col items-center gap-0.5" title={t('view.monthWears', { month, count })}>
                                  <div
                                    className="w-full bg-primary/70 rounded-t-sm min-h-[2px]"
                                    style={{ height: `${Math.max(height, 4)}%` }}
                                  />
                                  <span className="text-[9px] text-muted-foreground">{month.split('-')[1]}</span>
                                </div>
                              );
                            })}
                          </div>
                        </div>
                      )}

                      {/* Wear timeline */}
                      {wearHistory && wearHistory.length > 0 && (
                        <Collapsible open={showWearHistory} onOpenChange={setShowWearHistory}>
                          <CollapsibleTrigger className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground transition-colors">
                            <ChevronDown className={`h-3 w-3 transition-transform ${showWearHistory ? 'rotate-180' : ''}`} />
                            {t('view.timeline', { count: wearHistory.length })}
                          </CollapsibleTrigger>
                          <CollapsibleContent className="mt-1.5 space-y-1.5">
                            {wearHistory.map((entry) => (
                              <div key={entry.id} className="text-xs flex items-start gap-2">
                                <span className="text-muted-foreground whitespace-nowrap">
                                  {formatDate(entry.worn_at, locale)}
                                </span>
                                {entry.occasion && (
                                  <Badge variant="outline" className="text-[10px] h-4">{occasionLabel(entry.occasion)}</Badge>
                                )}
                                <ActedBy id={entry.logged_by_id} kind="logged" />
                                {entry.outfit && (
                                  <div className="flex -space-x-1">
                                    {entry.outfit.items.slice(0, 3).map((oi) => (
                                      <div
                                        key={oi.id}
                                        className="w-5 h-5 rounded-full bg-tile border-2 border-background overflow-hidden"
                                        title={oi.name || typeLabel(oi.type)}
                                      >
                                        {oi.thumbnail_url && (
                                          <Image
                                            src={oi.thumbnail_url}
                                            alt={oi.name || typeLabel(oi.type)}
                                            width={20}
                                            height={20}
                                            className="object-cover w-full h-full"
                                          />
                                        )}
                                      </div>
                                    ))}
                                  </div>
                                )}
                              </div>
                            ))}
                          </CollapsibleContent>
                        </Collapsible>
                      )}
                    </div>
                  )}

                  <ItemUsage itemId={item.id} />

                  {/* AI Analysis */}
                  {(hasAiTags || item.ai_description) && item.status === 'ready' && (
                    <div className="space-y-2 pt-2 border-t">
                      <div className="flex items-center gap-2 text-sm font-medium">
                        <Sparkles className="h-4 w-4 text-primary" />
                        {t('view.aiAnalysis')}
                        {item.ai_confidence !== undefined && item.ai_confidence > 0 && (
                          <Badge variant="secondary" className="text-xs">
                            {t('view.complete', { percent: Math.round(item.ai_confidence * 100) })}
                          </Badge>
                        )}
                        {item.tags?.logprobs_confidence != null && (
                          <Badge variant="outline" className="text-xs">
                            {t('view.confident', { percent: Math.round(item.tags.logprobs_confidence * 100) })}
                          </Badge>
                        )}
                      </div>
                      {item.ai_description && (
                        <p className="text-sm text-muted-foreground italic">
                          &ldquo;{item.ai_description}&rdquo;
                        </p>
                      )}
                      {hasAiTags && (
                        <div className="flex flex-wrap gap-1.5">
                          {/* One chip per word: a style and a formality can both be "Casual". */}
                          {Array.from(
                            new Set([
                              ...(tags.colors ?? []).map(colorLabel),
                              ...(tags.pattern ? [patternLabel(tags.pattern)] : []),
                              ...(tags.material ? [materialLabel(tags.material)] : []),
                              ...(tags.style ?? []).map(styleLabel),
                              ...(tags.season ?? []).map(seasonLabel),
                              ...(tags.formality ? [formalityLabel(tags.formality)] : []),
                              ...(tags.fit ? [t('view.fitBadge', { fit: fitLabel(tags.fit) })] : []),
                            ])
                          ).map((label) => (
                            <Badge key={label} variant="outline" className="text-xs">
                              {label}
                            </Badge>
                          ))}
                        </div>
                      )}
                    </div>
                  )}

                  {/* Notes */}
                  {(item.notes || productSite) && (
                    <div className="space-y-1 pt-2 border-t">
                      <div className="flex items-center justify-between gap-2">
                        <p className="text-sm font-medium">{t('notes')}</p>
                        {productSite && (
                          <a
                            href={item.tags?.source_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            title={productSite}
                            className="flex items-center gap-1 text-sm text-primary hover:underline"
                          >
                            <ExternalLink className="h-3.5 w-3.5" />
                            {t('viewProduct')}
                          </a>
                        )}
                      </div>
                      {item.notes && <p className="text-sm text-muted-foreground">{item.notes}</p>}
                    </div>
                  )}

                  {/* Metadata */}
                  <div className="text-xs text-muted-foreground pt-2 border-t">
                    {t('view.addedDate', { date: formatDate(item.created_at, locale) })}
                  </div>
                </div>
              )}
            </div>
            </div>

            {/* Delete button - separated from other actions for safety */}
            {!isEditing && (
              <div className="pt-4 border-t mt-4 flex flex-wrap gap-2">
                {tryOnAvailable && item.user_id === profile?.id && (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => router.push(`/dashboard/try-on?item=${item.id}`)}
                  >
                    <Wand2 className="h-4 w-4 mr-2" />
                    {t('actions.tryOn')}
                  </Button>
                )}
                {otherMembers.map((member) => (
                  <Button
                    key={member.id}
                    variant="ghost"
                    size="sm"
                    onClick={() => setMoveTo(member)}
                  >
                    <Users className="h-4 w-4 mr-2" />
                    {t('actions.moveTo', { name: member.display_name })}
                  </Button>
                ))}
                <Button
                  variant="ghost"
                  size="sm"
                  className="text-destructive hover:text-destructive hover:bg-destructive/10"
                  onClick={() => setShowDeleteConfirm(true)}
                >
                  <Trash2 className="h-4 w-4 mr-2" />
                  {t('actions.deleteItem')}
                </Button>
              </div>
            )}
          </div>
        </DialogContent>
      </Dialog>

      {showSplit && item.image_url && (
        <SplitPhotoDialog
          itemId={item.id}
          imageUrl={item.medium_url ?? item.image_url}
          open
          onClose={() => setShowSplit(false)}
          onDone={() => onOpenChange(false)}
        />
      )}

      <ReplaceAnalysisDialog
        open={showReplaceConfirm}
        onOpenChange={setShowReplaceConfirm}
        onConfirm={() => handleReanalyze(true)}
      />

      <AlertDialog open={moveTo !== null} onOpenChange={(open) => !open && setMoveTo(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {t('actions.moveConfirm', { name: moveTo?.display_name ?? '' })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {t('actions.moveDescription', {
                item: item.name || typeLabel(item.type),
                name: moveTo?.display_name ?? '',
              })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{tc('cancel')}</AlertDialogCancel>
            <AlertDialogAction onClick={handleMove} disabled={moveItem.isPending}>
              {moveItem.isPending ? <Loader2 className="h-4 w-4 animate-spin mr-2" /> : null}
              {t('actions.move')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* Delete Confirmation */}
      <AlertDialog open={showDeleteConfirm} onOpenChange={setShowDeleteConfirm}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t('actions.deleteConfirm')}</AlertDialogTitle>
            <AlertDialogDescription>
              {t('actions.deleteDescription', { name: item.name || typeLabel(item.type) })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{tc('cancel')}</AlertDialogCancel>
            <AlertDialogAction
              onClick={handleDelete}
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
              disabled={deleteItem.isPending}
            >
              {deleteItem.isPending ? (
                <Loader2 className="h-4 w-4 animate-spin mr-2" />
              ) : null}
              {tc('delete')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {aiUiEnabled && (
        <GeneratePairingsDialog
          item={item}
          open={showPairingsDialog}
          onOpenChange={setShowPairingsDialog}
        />
      )}
    </>
  );
}
