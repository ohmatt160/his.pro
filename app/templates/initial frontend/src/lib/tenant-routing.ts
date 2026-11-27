const DNS_LABEL_PATTERN = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;
const RESERVED_SUBDOMAINS = new Set([
  "admin",
  "api",
  "app",
  "assets",
  "auth",
  "cdn",
  "help",
  "mail",
  "static",
  "status",
  "support",
  "www",
]);

const normalizeHostname = (hostname: string) =>
  hostname.trim().toLowerCase().replace(/\.$/, "");

const isValidTenantBaseDomain = (value: string) => {
  const normalized = normalizeHostname(value);
  return (
    normalized.length <= 253 &&
    normalized.includes(".") &&
    normalized.split(".").every((label) => DNS_LABEL_PATTERN.test(label))
  );
};

const getConfiguredPublicAppOrigin = () => {
  const configured =
    import.meta.env.VITE_RESOLVED_PUBLIC_APP_ORIGIN ||
    import.meta.env.VITE_PUBLIC_APP_ORIGIN ||
    "";
  if (!configured) {
    return "";
  }

  try {
    const url = new URL(configured);
    const localHttp =
      url.protocol === "http:" &&
      (url.hostname === "localhost" || url.hostname === "127.0.0.1");
    if (
      (url.protocol !== "https:" && !localHttp) ||
      url.username ||
      url.password ||
      (url.pathname !== "/" && url.pathname !== "") ||
      url.search ||
      url.hash
    ) {
      throw new Error();
    }
    return url.origin;
  } catch {
    throw new Error("The configured public app origin is invalid.");
  }
};

export const getTenantBaseDomain = () => {
  const configured =
    import.meta.env.VITE_RESOLVED_TENANT_BASE_DOMAIN ||
    import.meta.env.VITE_TENANT_BASE_DOMAIN ||
    "";
  if (configured) {
    const normalized = normalizeHostname(configured);
    if (!isValidTenantBaseDomain(normalized)) {
      throw new Error("The configured tenant base domain is invalid.");
    }
    return normalized;
  }

  const publicOrigin = getConfiguredPublicAppOrigin();
  const inferred = publicOrigin
    ? normalizeHostname(new URL(publicOrigin).hostname)
    : "";
  return isValidTenantBaseDomain(inferred) ? inferred : "";
};

export const getPublicAppOrigin = () => {
  const configured = getConfiguredPublicAppOrigin();
  if (configured) {
    return configured;
  }

  const tenantBaseDomain = getTenantBaseDomain();
  if (tenantBaseDomain) {
    return `https://${tenantBaseDomain}`;
  }
  return typeof window !== "undefined" ? window.location.origin : "";
};

export const getPublicAppUrl = (path = "/login") => {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const origin = getPublicAppOrigin();
  return origin ? `${origin}${normalizedPath}` : normalizedPath;
};

export const isValidCanonicalSubdomain = (value: string) =>
  DNS_LABEL_PATTERN.test(value.trim().toLowerCase()) &&
  !RESERVED_SUBDOMAINS.has(value.trim().toLowerCase());

export const getCanonicalSubdomainFromHostname = (
  hostname = typeof window !== "undefined" ? window.location.hostname : "",
  baseDomain = getTenantBaseDomain()
) => {
  const normalizedHostname = normalizeHostname(hostname);
  const normalizedBaseDomain = normalizeHostname(baseDomain);
  if (!isValidTenantBaseDomain(normalizedBaseDomain)) {
    return "";
  }
  const publicAppOrigin = getConfiguredPublicAppOrigin();
  if (
    publicAppOrigin &&
    normalizedHostname === normalizeHostname(new URL(publicAppOrigin).hostname)
  ) {
    return "";
  }
  const suffix = `.${normalizedBaseDomain}`;

  if (normalizedHostname.endsWith(suffix)) {
    const subdomain = normalizedHostname.slice(0, -suffix.length);
    if (isValidCanonicalSubdomain(subdomain)) {
      return subdomain;
    }
  }

  if (publicAppOrigin) {
    const publicHostname = normalizeHostname(new URL(publicAppOrigin).hostname);
    if (
      publicHostname.endsWith(suffix) &&
      normalizedHostname.endsWith(`.${publicHostname}`)
    ) {
      const subdomain = normalizedHostname.slice(0, -`.${publicHostname}`.length);
      if (isValidCanonicalSubdomain(subdomain)) {
        return subdomain;
      }
    }
  }

  return "";
};

export const isCanonicalTenantHost = () =>
  Boolean(getCanonicalSubdomainFromHostname());

export const getCanonicalTenantOrigin = (
  canonicalSubdomain: string,
  baseDomain = getTenantBaseDomain()
) => {
  const normalized = canonicalSubdomain.trim().toLowerCase();
  if (!isValidCanonicalSubdomain(normalized)) {
    throw new Error("A valid facility subdomain is required.");
  }
  const normalizedBaseDomain = normalizeHostname(baseDomain);
  if (!isValidTenantBaseDomain(normalizedBaseDomain)) {
    throw new Error("A valid tenant base domain is required.");
  }

  return `https://${normalized}.${normalizedBaseDomain}`;
};

export const getCanonicalTenantUrl = (
  canonicalSubdomain: string,
  path = "/login",
  baseDomain = getTenantBaseDomain()
) => {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return `${getCanonicalTenantOrigin(canonicalSubdomain, baseDomain)}${normalizedPath}`;
};

export const getTenantPath = (canonicalPath: string, legacyPath: string) =>
  isCanonicalTenantHost() ? canonicalPath : legacyPath;

export const getCurrentBranchSlugFromPath = (facilitySlug: string) => {
  if (typeof window === "undefined") {
    return "";
  }

  const canonicalMatch = window.location.pathname.match(
    /^\/branches\/([^/]+)(?:\/|$)/
  );
  if (canonicalMatch) {
    return canonicalMatch[1];
  }

  if (!facilitySlug) {
    return "";
  }
  const escapedFacilitySlug = facilitySlug.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const legacyMatch = window.location.pathname.match(
    new RegExp(`^/${escapedFacilitySlug}/branches/([^/]+)(?:/|$)`)
  );
  return legacyMatch?.[1] || "";
};

export const getCanonicalPathForLegacyPath = (
  pathname: string,
  facilitySlug: string
) => {
  if (!facilitySlug) {
    return pathname;
  }

  const escapedSlug = facilitySlug.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const rules: Array<[RegExp, (match: RegExpMatchArray) => string]> = [
    [new RegExp(`^/login/${escapedSlug}/?$`), () => "/login"],
    [new RegExp(`^/${escapedSlug}(?:/login)?/?$`), () => "/login"],
    [
      new RegExp(`^/dashboard/${escapedSlug}(?<rest>/.*)?$`),
      (match) => `/dashboard${match.groups?.rest || ""}`,
    ],
    [new RegExp(`^/portal/${escapedSlug}/?$`), () => "/portal"],
    [
      new RegExp(`^/${escapedSlug}/branches/(?<branch>[^/]+)(?<rest>/.*)?$`),
      (match) => `/branches/${match.groups?.branch}${match.groups?.rest || ""}`,
    ],
    [new RegExp(`^/workspace-ready/${escapedSlug}/?$`), () => "/workspace-ready"],
    [new RegExp(`^/hospital/${escapedSlug}/?$`), () => "/hospital"],
  ];

  for (const [pattern, destination] of rules) {
    const match = pathname.match(pattern);
    if (match) {
      return destination(match);
    }
  }

  return pathname;
};
