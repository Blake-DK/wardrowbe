import { useSyncExternalStore } from 'react';
import { api } from '@/lib/api';
import { ITEM_ROLE } from '@/lib/generated/garment-vocabulary';

// A type someone added in Settings: the value an item stores, and how it is worn.
export interface CustomItemType {
  value: string;
  role: string;
}

// Kept outside React Query so the type pickers can read the list wherever they render; the
// dashboard loads it once and Settings reloads it after a change.
let current: CustomItemType[] = [];
const listeners = new Set<() => void>();

function set(next: CustomItemType[]) {
  for (const type of current) delete ITEM_ROLE[type.value];
  // The outfit canvas orders items by role, so the added types join the built-in ones there.
  for (const type of next) ITEM_ROLE[type.value] = type.role;
  current = next;
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

const snapshot = () => current;

export function useCustomItemTypes(): CustomItemType[] {
  return useSyncExternalStore(subscribe, snapshot, snapshot);
}

export async function loadCustomItemTypes(): Promise<void> {
  set(await api.get<CustomItemType[]>('/item-types'));
}

export async function addCustomItemType(name: string, role: string): Promise<void> {
  await api.post<CustomItemType>('/item-types', { name, role });
  await loadCustomItemTypes();
}

export async function removeCustomItemType(value: string): Promise<void> {
  await api.delete<void>(`/item-types/${encodeURIComponent(value)}`);
  await loadCustomItemTypes();
}
