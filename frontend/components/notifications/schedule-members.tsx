'use client';

import { toast } from 'sonner';
import { Calendar, LogOut } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { Label } from '@/components/ui/label';
import { useCurrentFamilyMember, useFamily } from '@/lib/hooks/use-family';
import { useJoinedSchedules, useLeaveSchedule } from '@/lib/hooks/use-notifications';
import { useOccasionLabel } from '@/lib/hooks/use-translated-constants';
import { useDescribeError } from '@/lib/errors';

export const WEEK_DAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday'] as const;

// Who else a schedule dresses: any other family member. With anyone ticked it makes a matching
// set, each person getting their own look and their own notification.
export function ScheduleMembersPicker({
  value,
  onChange,
  idPrefix,
  disabled,
}: {
  value: string[];
  onChange: (ids: string[]) => void;
  idPrefix: string;
  disabled?: boolean;
}) {
  const t = useTranslations('notifications.schedule.members');
  const { data: family } = useFamily();
  const { member: me } = useCurrentFamilyMember(family);
  const others = (family?.members ?? []).filter((m) => m.id !== me?.id);
  if (!me || others.length === 0) return null;

  const toggle = (id: string, on: boolean) =>
    onChange(on ? [...value.filter((v) => v !== id), id] : value.filter((v) => v !== id));

  return (
    <fieldset className="space-y-2">
      <legend className="text-sm font-medium">{t('label')}</legend>
      <p className="text-xs text-muted-foreground">{t('hint')}</p>
      <div className="flex flex-wrap gap-x-4 gap-y-2">
        {others.map((member) => (
          <div key={member.id} className="flex items-center gap-2">
            <Checkbox
              id={`${idPrefix}-${member.id}`}
              checked={value.includes(member.id)}
              disabled={disabled}
              onCheckedChange={(on) => toggle(member.id, on === true)}
            />
            <Label htmlFor={`${idPrefix}-${member.id}`} className="text-sm cursor-pointer">
              {member.display_name}
            </Label>
          </div>
        ))}
      </div>
    </fieldset>
  );
}

// "Schedules you're in": other people's schedules that dress you too, each with Take me off.
export function JoinedSchedules() {
  const t = useTranslations('notifications');
  const occasionLabel = useOccasionLabel();
  const describe = useDescribeError();
  const { data: joined } = useJoinedSchedules();
  const leave = useLeaveSchedule();
  if (!joined) return null;

  const takeMeOff = async (id: string) => {
    try {
      await leave.mutateAsync(id);
      toast.success(t('schedule.joined.takenOff'));
    } catch (error) {
      toast.error(describe(error, t('schedule.joined.takeOffFailed')));
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Calendar className="h-5 w-5" />
          {t('schedule.joined.title')}
        </CardTitle>
        <CardDescription>{t('schedule.joined.description')}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {joined.length === 0 && (
          <p className="text-sm text-muted-foreground">{t('schedule.joined.none')}</p>
        )}
        {joined.map((schedule) => (
          <div key={schedule.id} className="p-4 border rounded-lg flex items-center justify-between gap-3">
            <div>
              <p className="font-medium">
                {t('schedule.joined.whose', {
                  name: schedule.owner_name,
                  day: t(`days.${WEEK_DAYS[schedule.day_of_week]}`),
                })}
              </p>
              <p className="text-sm text-muted-foreground">
                {t('schedule.summary', {
                  time: schedule.notification_time,
                  occasion: occasionLabel(schedule.occasion),
                })}
              </p>
            </div>
            <Button
              variant="outline"
              size="sm"
              onClick={() => takeMeOff(schedule.id)}
              disabled={leave.isPending}
            >
              <LogOut className="h-4 w-4 mr-2" />
              {t('schedule.joined.takeMeOff')}
            </Button>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}
