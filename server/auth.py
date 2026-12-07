"""鉴权：节点令牌（Bearer）与管理员（Session 或 X-Admin-Token）。"""
import hashlib
import hmac
import secrets

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from server.config import settings
from server.db import get_db
from server.models import Node


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> str:
    return "nt_" + secrets.token_urlsafe(32)


def require_node(authorization: str = Header(default=""), db: Session = Depends(get_db)) -> Node:
    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(401, "缺少节点令牌")
    node = db.scalar(select(Node).where(Node.token_hash == hash_token(token)))
    if node is None:
        raise HTTPException(401, "节点令牌无效")
    return node


def is_admin(request: Request) -> bool:
    if request.session.get("admin"):
        return True
    t = request.headers.get("x-admin-token", "")
    return bool(t) and hmac.compare_digest(t, settings.admin_password)


def require_admin(request: Request):
    if not is_admin(request):
        raise HTTPException(401, "需要管理员登录")
