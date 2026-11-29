import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { isProtectedPath } from "./lib/protected-paths";

// Next.js 16 renamed the `middleware.ts` convention to `proxy.ts`; a root
// middleware file is no longer invoked, which silently disabled both guards
// below. Keep this file at the same level as `app/` and export `proxy`.
const LOGIN_PATH = "/login";
const APP_HOME = "/dashboard";
const LOGIN_RESULT_PARAMS = ["code", "error", "oauth", "message", "expired"];

export function proxy(request: NextRequest) {
  const { pathname } = request.nextUrl;
  const sessionActive = request.cookies.get("session_active")?.value;

  if (isProtectedPath(pathname) && !sessionActive) {
    const loginUrl = new URL(LOGIN_PATH, request.url);
    loginUrl.searchParams.set("redirect", pathname);
    return NextResponse.redirect(loginUrl);
  }

  // A signed-in visitor has no reason to start another OAuth round trip. The
  // sibling apps both bounce auth pages home; without this guard a user who
  // just finished GitHub can open /login, click Google, and land on a
  // provider-mismatch error for a session that was never broken. Handoff codes
  // and explicit auth errors still render so a failed attempt can explain itself.
  const isLoginResult = LOGIN_RESULT_PARAMS.some((param) =>
    request.nextUrl.searchParams.has(param),
  );
  if (sessionActive && pathname === LOGIN_PATH && !isLoginResult) {
    return NextResponse.redirect(new URL(APP_HOME, request.url));
  }

  return NextResponse.next();
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico|sitemap.xml|robots.txt|api).*)"],
};
