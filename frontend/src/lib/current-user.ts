import { jwtDecode } from 'jwt-decode';

import { getToken } from '@/context/auth';

// the access token carries the Django user pk as user_id
export function getCurrentUserId(): number | null {
  const access = getToken('access');
  if (!access) return null;
  try {
    const payload = jwtDecode<{ user_id?: number }>(access);
    return payload.user_id ?? null;
  } catch {
    return null;
  }
}
