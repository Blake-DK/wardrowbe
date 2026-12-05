'use client';

import { useState, type CSSProperties } from 'react';
import { Camera, Loader2, Tag } from 'lucide-react';
import { toast } from 'sonner';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { useAddFromLabel, useReadLabel, type LabelFields } from '@/lib/hooks/use-photo-matching';
import { useClothingColors, useClothingTypes } from '@/lib/hooks/use-translated-constants';
import { ACCEPTED_IMAGE_INPUT } from '@/lib/image-types';
import { useDescribeError } from '@/lib/errors';

// The file input covers its big button, so the tap lands on the input itself (Safari on
// iPhone can ignore a scripted click on a hidden input).
const COVERING_INPUT: CSSProperties = {
  position: 'absolute',
  inset: 0,
  width: '100%',
  height: '100%',
  opacity: 0,
  cursor: 'pointer',
};

type Field =
  | 'type'
  | 'name'
  | 'brand'
  | 'primaryColor'
  | 'articleNumber'
  | 'size'
  | 'material'
  | 'shop';
type Fields = Record<Field, string>;

const EMPTY: Fields = {
  type: '',
  name: '',
  brand: '',
  primaryColor: '',
  articleNumber: '',
  size: '',
  material: '',
  shop: '',
};

function fromLabel(read: LabelFields): Fields {
  return {
    type: read.item_type ?? '',
    name: read.product_name ?? '',
    brand: read.brand ?? '',
    primaryColor: read.primary_color ?? '',
    articleNumber: read.article_number ?? '',
    size: read.size ?? '',
    material: read.material ?? '',
    shop: read.shop ?? '',
  };
}

function PhotoButton({
  label,
  hint,
  onPick,
}: {
  label: string;
  hint: string;
  onPick: (file: File) => void;
}) {
  return (
    <div className="space-y-2">
      <div className="relative flex h-32 w-full flex-col items-center justify-center gap-2 rounded-lg border-2 border-dashed border-primary/50 bg-primary/5 text-base font-medium">
        <Camera className="h-8 w-8" />
        {label}
        <input
          type="file"
          accept={ACCEPTED_IMAGE_INPUT}
          aria-label={label}
          style={COVERING_INPUT}
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = '';
            if (file) onPick(file);
          }}
        />
      </div>
      <p className="text-center text-sm text-muted-foreground">{hint}</p>
    </div>
  );
}

export function LabelScan({ onDone }: { onDone: () => void }) {
  const t = useTranslations('wardrobe.addItem');
  const describeError = useDescribeError();
  const clothingTypes = useClothingTypes();
  const clothingColors = useClothingColors();
  const readLabel = useReadLabel();
  const addFromLabel = useAddFromLabel();

  const [label, setLabel] = useState<File | null>(null);
  const [image, setImage] = useState<File | null>(null);
  // The owner skipped the item photo: the tag photo stands in until the search finds one.
  const [skipped, setSkipped] = useState(false);
  const [labelPreview, setLabelPreview] = useState<string | null>(null);
  const [imagePreview, setImagePreview] = useState<string | null>(null);
  // edited: fields the owner has typed in, which a read that arrives later never overwrites.
  const [form, setForm] = useState<{ fields: Fields; edited: Field[] }>({
    fields: EMPTY,
    edited: [],
  });
  const fields = form.fields;
  const [read, setRead] = useState<LabelFields | null>(null);
  const [readState, setReadState] = useState<'reading' | 'done' | 'failed'>('reading');

  const preview = (file: File, set: (url: string) => void) => {
    const reader = new FileReader();
    reader.onloadend = () => set(reader.result as string);
    reader.readAsDataURL(file);
  };

  const pickLabel = (file: File) => {
    setLabel(file);
    preview(file, setLabelPreview);
    setReadState('reading');
    // mutate's own callbacks run for the latest call only, so a retaken tag's read wins.
    readLabel.mutate(file, {
      onSuccess: (data) => {
        setRead(data);
        const found = fromLabel(data);
        setForm((current) => {
          const next = { ...current.fields };
          for (const key of Object.keys(found) as Field[]) {
            if (!current.edited.includes(key) && found[key]) next[key] = found[key];
          }
          return { ...current, fields: next };
        });
        setReadState(Object.values(found).some(Boolean) ? 'done' : 'failed');
      },
      onError: () => setReadState('failed'),
    });
  };

  const pickImage = (file: File) => {
    setImage(file);
    preview(file, setImagePreview);
  };

  const setField = (key: Field, value: string) => {
    setForm((current) => ({
      fields: { ...current.fields, [key]: value },
      edited: current.edited.includes(key) ? current.edited : [...current.edited, key],
    }));
  };

  const save = async () => {
    if (!label || (!image && !skipped)) return;
    try {
      await addFromLabel.mutateAsync({
        label,
        image: image ?? undefined,
        type: fields.type,
        name: fields.name.slice(0, 100),
        brand: fields.brand,
        primaryColor: fields.primaryColor,
        productName: fields.name,
        articleNumber: fields.articleNumber,
        colour: read?.colour ?? undefined,
        size: fields.size,
        material: fields.material,
        shop: fields.shop,
        productUrl: read?.product_url ?? undefined,
        barcode: read?.barcode ?? undefined,
      });
      toast.success(t('labelScan.saved'));
      onDone();
    } catch (error) {
      toast.error(describeError(error, t('labelScan.saveFailed')));
    }
  };

  if (!label) {
    return (
      <div className="space-y-4">
        <p className="text-sm text-muted-foreground">{t('labelScan.intro')}</p>
        <PhotoButton
          label={t('labelScan.tagButton')}
          hint={t('labelScan.tagHint')}
          onPick={pickLabel}
        />
      </div>
    );
  }

  const status =
    readState === 'reading' ? (
      <p className="flex items-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" />
        {t('labelScan.reading')}
      </p>
    ) : (
      <p className="flex items-center gap-2 text-sm text-muted-foreground">
        <Tag className="h-4 w-4" />
        {readState === 'done' ? t('labelScan.readDone') : t('labelScan.readFailed')}
      </p>
    );

  const thumbs = (
    <div className="grid grid-cols-2 gap-3">
      {[
        { src: labelPreview, alt: t('labelScan.tagAlt'), retake: t('labelScan.retakeTag'), pick: pickLabel },
        {
          src: imagePreview,
          alt: t('labelScan.itemAlt'),
          retake: image ? t('labelScan.retakeItem') : t('labelScan.addItemPhoto'),
          pick: pickImage,
        },
      ].map((photo) => (
        <div key={photo.alt} className="space-y-1">
          {photo.src && (
            <img src={photo.src} alt={photo.alt} className="h-28 w-full rounded-lg object-cover" />
          )}
          <div className="relative">
            <Button type="button" variant="outline" className="h-11 w-full">
              {photo.retake}
            </Button>
            <input
              type="file"
              accept={ACCEPTED_IMAGE_INPUT}
              aria-label={photo.retake}
              style={COVERING_INPUT}
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = '';
                if (file) photo.pick(file);
              }}
            />
          </div>
        </div>
      ))}
    </div>
  );

  if (!image && !skipped) {
    // Shows what the tag gave straight away, before the review form.
    const found = [read?.brand, read?.product_name, read?.article_number]
      .filter(Boolean)
      .join(' · ');
    return (
      <div className="space-y-4">
        {readState === 'done' && found ? (
          <p className="flex items-center gap-2 text-sm font-medium">
            <Tag className="h-4 w-4 shrink-0" />
            {t('labelScan.readFound', { found })}
          </p>
        ) : (
          status
        )}
        <PhotoButton
          label={t('labelScan.itemButton')}
          hint={t('labelScan.itemHint')}
          onPick={pickImage}
        />
        <Button
          type="button"
          variant="outline"
          className="h-12 w-full text-base"
          onClick={() => setSkipped(true)}
        >
          {t('labelScan.skipItem')}
        </Button>
      </div>
    );
  }

  const text = (key: Field, title: string) => (
    <div className="space-y-1">
      <Label htmlFor={`label-scan-${key}`}>{title}</Label>
      <Input
        id={`label-scan-${key}`}
        className="h-11"
        value={fields[key]}
        onChange={(e) => setField(key, e.target.value)}
      />
    </div>
  );

  return (
    <div className="space-y-4">
      {thumbs}
      {status}
      <div className="space-y-3">
        <div className="space-y-1">
          <Label>{t('labelScan.type')}</Label>
          <Select value={fields.type} onValueChange={(value) => setField('type', value)}>
            <SelectTrigger className="h-11">
              <SelectValue placeholder={t('selectPlaceholder')} />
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
        {text('name', t('labelScan.name'))}
        <div className="grid grid-cols-2 gap-3">
          {text('brand', t('labelScan.brand'))}
          <div className="space-y-1">
            <Label>{t('labelScan.colour')}</Label>
            <Select
              value={fields.primaryColor}
              onValueChange={(value) => setField('primaryColor', value)}
            >
              <SelectTrigger className="h-11">
                <SelectValue placeholder={t('selectPlaceholder')} />
              </SelectTrigger>
              <SelectContent>
                {clothingColors.map((c) => (
                  <SelectItem key={c.value} value={c.value}>
                    <div className="flex items-center gap-2">
                      <div
                        className="h-3 w-3 rounded-full border"
                        style={{ backgroundColor: c.hex }}
                      />
                      {c.name}
                    </div>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>
        {text('articleNumber', t('labelScan.articleNumber'))}
        <div className="grid grid-cols-2 gap-3">
          {text('size', t('labelScan.size'))}
          {text('shop', t('labelScan.shop'))}
        </div>
        {text('material', t('labelScan.material'))}
      </div>
      <Button
        type="button"
        className="h-12 w-full text-base"
        onClick={save}
        disabled={addFromLabel.isPending}
      >
        {addFromLabel.isPending ? (
          <>
            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            {t('labelScan.saving')}
          </>
        ) : (
          t('labelScan.save')
        )}
      </Button>
    </div>
  );
}
