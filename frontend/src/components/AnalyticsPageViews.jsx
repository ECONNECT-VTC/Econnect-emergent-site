import { useEffect, useRef } from 'react';
import { useLocation } from 'react-router-dom';
import { trackPublicPageView } from '@/utils/analytics';

export default function AnalyticsPageViews() {
  const location = useLocation();
  const lastObservedRoute = useRef(null);

  useEffect(() => {
    const route = `${location.pathname}${location.search}`;
    if (lastObservedRoute.current === route) return;
    lastObservedRoute.current = route;
    trackPublicPageView(location.pathname, location.search);
  }, [location.pathname, location.search]);

  return null;
}
