"""Notification and dashboard routes under /notifications (empty in M5-A0).

Needed so the router and its prefix are mounted once in main.py; the endpoints arrive in M5-A10
(VIEW_DASHBOARD at /notifications/dashboard, plus the in-app bell list).
"""

from fastapi import APIRouter

router = APIRouter(prefix="/notifications", tags=["notifications"])
