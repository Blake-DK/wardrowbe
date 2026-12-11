'use client';

import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { Loader2, Users } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Label } from '@/components/ui/label';
import { Switch } from '@/components/ui/switch';
import { BriefFields, EMPTY_BRIEF } from '@/components/outfits/brief-fields';
import type { DayWhen } from '@/components/outfits/week-view';
import { useDescribeError } from '@/lib/errors';
import { useFamily } from '@/lib/hooks/use-family';
import { useStartGroup } from '@/lib/hooks/use-outfit-groups';
import { useOccasionLabel } from '@/lib/hooks/use-translated-constants';

// Who is in a matching set: any family members, present or not, with or without the starter.
export function MatchDialog({
  day,
  dayTitle,
  dayWhen,
  occasion,
  onClose,
}: {
  day: string;
  dayTitle: string;
  dayWhen: DayWhen;
  occasion: string;
  onClose: () => void;
}) {
  const t = useTranslations('outfits.groups');
  const router = useRouter();
  const describeError = useDescribeError();
  const occasionLabel = useOccasionLabel();
  const { data: family } = useFamily();
  const start = useStartGroup();
  const members = family?.members ?? [];
  const [picked, setPicked] = useState<string[] | null>(null);
  const chosen = picked ?? members.map((m) => m.id);
  const [ownBrief, setOwnBrief] = useState(false);
  const [brief, setBrief] = useState(EMPTY_BRIEF);

  const toggle = (id: string, on: boolean) =>
    setPicked(on ? [...chosen, id] : chosen.filter((m) => m !== id));

  const submit = () =>
    start.mutate(
      { member_ids: chosen, occasion, day, ...(ownBrief ? { brief } : {}) },
      {
        onSuccess: (group) => {
          onClose();
          router.push(`/dashboard/outfits/groups/${group.id}`);
        },
        onError: (error) => toast.error(describeError(error, t('startFailed'))),
      }
    );

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t('title')}</DialogTitle>
          <DialogDescription>
            {t('description', { occasion: occasionLabel(occasion), day: dayTitle, when: dayWhen })}
          </DialogDescription>
        </DialogHeader>
        <fieldset className="space-y-2">
          <legend className="text-sm font-medium">{t('who')}</legend>
          {members.map((member) => (
            <div key={member.id} className="flex items-center gap-2">
              <Checkbox
                id={`match-${member.id}`}
                checked={chosen.includes(member.id)}
                onCheckedChange={(on) => toggle(member.id, on === true)}
              />
              <Label htmlFor={`match-${member.id}`}>{member.display_name}</Label>
            </div>
          ))}
        </fieldset>
        <div className="flex items-center gap-2">
          <Switch id="match-own-brief" checked={ownBrief} onCheckedChange={setOwnBrief} />
          <Label htmlFor="match-own-brief">{t('ownBrief')}</Label>
        </div>
        {ownBrief ? (
          <BriefFields value={brief} onChange={setBrief} />
        ) : (
          <p className="text-sm text-muted-foreground">{t('proposedBrief')}</p>
        )}
        <DialogFooter>
          <Button onClick={submit} disabled={chosen.length === 0 || start.isPending}>
            {start.isPending ? (
              <Loader2 className="h-4 w-4 mr-1 animate-spin" />
            ) : (
              <Users className="h-4 w-4 mr-1" />
            )}
            {start.isPending ? t('starting') : t('start')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
