import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { isProtectedPath } from "@/lib/protected-paths";

// A signed-in visitor has no reason to start another OAuth round trip. The two
// sibling apps both bounce auth pages home; without this guard a user who just
// finished GitHub can open /login, click Google, and land on a provider-mismatch
// error for a session that was never broken.
const LOGIN_PATH = "/login";
const APP_HOME = "/dashboard";
const LOGIN_RESULT_PARAMS = ["code", "error", "oauth", "message", "expired"];

export function middleware(request: NextRequest) {
  const { pathname } = request.nextUrl;
  const sessionActive = request.cookies.get("session_active")?.value;

  const isProtected = isProtectedPath(pathname);

  if (isProtected && !sessionActive) {
    const loginUrl = new URL(LOGIN_PATH, request.url);
    loginUrl.searchParams.set("redirect", pathname);
    return NextResponse.redirect(loginUrl);
  }

  // Let the one-time handoff code and explicit auth errors finish rendering;
  // only bare /login navigations are bounced.
  const isLoginResult =
    LOGIN_RESULT_PARAMS.some((param) => request.nextUrl.searchParams.has(param));
  if (sessionActive && pathname === LOGIN_PATH && !isLoginResult) {
    return NextResponse.redirect(new URL(APP_HOME, request.url));
  }

  return NextResponse.next();
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico|sitemap.xml|robots.txt|api).*)"],
};
