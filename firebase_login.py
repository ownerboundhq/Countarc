"""Optional Firebase Google sign-in; preserve existing verified Google identities."""
import os
import time

def config():
    project = os.getenv("COUNTARC_FIREBASE_PROJECT_ID", "").strip()
    key = os.getenv("COUNTARC_FIREBASE_API_KEY", "").strip()
    domain = os.getenv("COUNTARC_FIREBASE_AUTH_DOMAIN", "").strip()
    if not all((project, key, domain)):
        return None
    return {"projectId": project, "apiKey": key, "authDomain": domain}

def identity(claims, project, now=None):
    now = time.time() if now is None else now
    firebase = claims.get("firebase") or {}
    identities = firebase.get("identities") or {}
    subjects = identities.get("google.com")
    if (claims.get("aud") != project or
        claims.get("iss") != "https://securetoken.google.com/" + project or
        firebase.get("sign_in_provider") != "google.com" or
        claims.get("email_verified") is not True or
        not isinstance(claims.get("email"), str) or not claims["email"] or
        not isinstance(claims.get("sub"), str) or not claims["sub"] or
        not isinstance(subjects, list) or len(subjects) != 1 or
        not isinstance(subjects[0], str) or not subjects[0] or
        not isinstance(claims.get("auth_time"), (int, float)) or
        not 0 <= now - claims["auth_time"] <= 600):
        raise ValueError("Verified recent Google sign-in required")
    # The Google provider subject, not the Firebase UID, preserves tenant ownership.
    return {"sub": subjects[0], "email": claims["email"], "email_verified": True}

def verify(token):
    from google.oauth2 import id_token
    from google.auth.transport.requests import Request
    settings = config()
    if not settings or not isinstance(token, str) or not 1 <= len(token) <= 12000:
        raise ValueError("Firebase sign-in unavailable")
    claims = id_token.verify_firebase_token(token, Request(), audience=settings["projectId"])
    return identity(claims, settings["projectId"])
