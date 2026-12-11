'use client';

import { InsightsStatistics } from '@/components/insights-statistics';
import { InsightsLearned } from '@/components/insights-learned';
import { useAiUiEnabled } from '@/lib/hooks/use-features';

// One page in plain sections; what the app has learned comes from the AI, so it is hidden when
// the AI is off.
export default function InsightsPage() {
  const aiUiEnabled = useAiUiEnabled();
  return (
    <div className="space-y-10">
      <InsightsStatistics />
      {aiUiEnabled === false ? null : <InsightsLearned />}
    </div>
  );
}
