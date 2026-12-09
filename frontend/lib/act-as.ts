import { useEffect, useState } from 'react';

// Family members can switch to each other. The choice is a cookie, so every request the app
// makes (fetch, uploads, images) carries it; the backend checks the family on each one.
export const ACT_AS_COOKIE = 'wardrowbe_act_as';

export function actingAs(): string | null {
  const match = document.cookie.match(new RegExp(`(?:^|; )${ACT_AS_COOKIE}=([^;]+)`));
  return match ? decodeURIComponent(match[1]) : null;
}

// null switches back to yourself. A full reload drops everything cached for the other person.
export function switchPerson(memberId: string | null) {
  const secure = window.location.protocol === 'https:' ? ';Secure' : '';
  document.cookie = memberId
    ? `${ACT_AS_COOKIE}=${encodeURIComponent(memberId)};path=/;SameSite=Strict${secure}`
    : `${ACT_AS_COOKIE}=;path=/;max-age=0;SameSite=Strict${secure}`;
  window.location.assign('/dashboard');
}

// The member being acted as, read after mount: the cookie is not known while rendering on the
// server.
export function useActingAs(): string | null {
  const [id, setId] = useState<string | null>(null);
  useEffect(() => setId(actingAs()), []);
  return id;
}
