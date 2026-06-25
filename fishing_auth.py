# -*- coding: utf-8 -*-
"""
NAGSI Fishing Bot - 권한/경고/벤 시스템 + 공통 인증 데코레이터.

`require_auth`/`admin_only`는 거의 모든 명령어·콜백 핸들러가 공유하는
공통 진입점 체크(점검 모드, 벤, 채팅방 승인, 관리자 권한)이다. 명령어/콜백/
암호화폐 등 상위 모듈들이 서로를 거치지 않고 이 체크를 가져다 쓸 수 있도록
fishing_database 바로 위 계층에 별도 모듈로 분리했다.
"""

from functools import wraps

from telegram import Update
from telegram.ext import ContextTypes

import fishing_config as config
import fishing_state as state
import fishing_database as database


def add_warning(user_id: int) -> tuple[int, bool]:
    """경고 추가 및 벤 여부 반환"""
    if user_id not in state.user_warnings:
        state.user_warnings[user_id] = 0

    state.user_warnings[user_id] += 1

    if state.user_warnings[user_id] >= 3:
        state.banned_users.add(user_id)
        return state.user_warnings[user_id], True

    return state.user_warnings[user_id], False


def remove_warning(user_id: int) -> int:
    """경고 차감"""
    if user_id in state.user_warnings and state.user_warnings[user_id] > 0:
        state.user_warnings[user_id] -= 1
        if state.user_warnings[user_id] == 0:
            del state.user_warnings[user_id]
        return state.user_warnings[user_id]
    return 0


def unban_user(user_id: int):
    """사용자 벤 해제"""
    state.banned_users.discard(user_id)
    state.user_warnings[user_id] = 0


def is_banned(user_id: int) -> bool:
    """벤 여부 확인"""
    return user_id in state.banned_users


async def check_maintenance(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """점검 모드 및 벤 체크"""
    user_id = update.effective_user.id

    # 벤 체크
    if is_banned(user_id):
        if update.effective_message:
            await update.effective_message.reply_text("🚫 그냥 개병신 이라네요 다들 벤치세요 ~ 평생 뜹니다.")
        elif update.callback_query:
            await update.callback_query.answer("🚫 2,000테더 미수. 해당 사용자 채놀 제류사 전부 공격 예정. 정보 구매합니다.", show_alert=True)
        return True

    # 점검 모드 체크
    if state.maintenance_mode and user_id not in config.ADMINS:
        if update.effective_message:
            await update.effective_message.reply_text("🔧 현재 점검 중입니다. 잠시 후 다시 시도해주세요.")
        elif update.callback_query:
            await update.callback_query.answer("🔧 현재 점검 중입니다. 잠시 후 다시 시도해주세요.", show_alert=True)
        return True
    return False


async def check_chat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """채팅방 권한 체크"""
    try:
        if update.effective_chat.type != "private":
            chat_id = update.effective_chat.id
            approved = database.get_chat_setting(chat_id)
            if not approved:
                chat_name = update.effective_chat.title or update.effective_chat.username or "N/A"
                user_tag = update.effective_user.username or update.effective_user.first_name or "Unknown"

                await update.effective_message.reply_text(
                    "⚠️ 이 채팅방은 아직 승인되지 않았습니다.\n공지방 고정메시지 확인 바랍니다.",
                    parse_mode="HTML"
                )

                # 관리자에게 알림
                for adm in config.ADMINS:
                    try:
                        await context.bot.send_message(
                            adm,
                            text=f"🚫 미승인 채팅방 사용:\n방 ID: {chat_id}\n방 이름: {chat_name}\n사용자: {user_tag}"
                        )
                    except Exception as e:
                        print(f"관리자 알림 전송 실패: {e}")
                return False
        return True
    except Exception as e:
        print(f"채팅방 권한 체크 오류: {e}")
        return False


def require_auth(func):
    """권한 체크 데코레이터"""
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if await check_maintenance(update, context):
            return
        if update.effective_chat.type != "private":
            if not await check_chat(update, context):
                return
        return await func(update, context)
    return wrapper


def admin_only(func):
    """관리자 전용 데코레이터"""
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if update.effective_user.id not in config.ADMINS:
            await update.effective_message.reply_text("⛔ 권한이 없습니다.")
            return
        return await func(update, context)
    return wrapper
