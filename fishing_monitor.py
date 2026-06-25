# -*- coding: utf-8 -*-
"""
NAGSI Fishing Bot - 봇 모니터링 및 주기적 유지보수 작업 (원본 "파트 9" 모니터링 구간).

버그 수정 메모:
1. `database_maintenance()`가 원본에서 PVP 제한 정리를 `sqlite3.connect(DB_FILE)`로
   직접 열어서 처리했다 (fishing_database.py의 `get_db_connection()` 컨텍스트
   매니저를 쓰지 않는 구버전 패턴). `fishing_database.cleanup_old_pvp_limits()`로
   옮기고 여기서는 그 결과(삭제된 행 수)만 받아 로그를 찍는다.
2. 경매 만료 정리는 `fishing_auction.cleanup_expired_auctions()`(이미
   `fishing_database.remove_expired_auctions()`에 위임하는 정수 카운트
   래퍼)를 그대로 재사용한다.
"""

import datetime
import traceback

from telegram.ext import ContextTypes

import fishing_auction as auction
import fishing_config as config
import fishing_database as database
import fishing_state as state
import fishing_utils as utils


class BotMonitor:
    """봇 모니터링 클래스"""

    def __init__(self):
        self.start_time = datetime.datetime.now()
        self.message_count = 0
        self.error_count = 0
        self.last_health_check = datetime.datetime.now()

    def log_message(self):
        """메시지 처리 로그"""
        self.message_count += 1

    def log_error(self):
        """오류 로그"""
        self.error_count += 1

    def get_stats(self):
        """통계 반환"""
        uptime = datetime.datetime.now() - self.start_time
        return {
            "uptime": uptime,
            "messages": self.message_count,
            "errors": self.error_count,
            "users": len(state.users),
            "memory_mb": utils.get_memory_usage_mb(),
        }


# 전역 모니터 인스턴스
bot_monitor = BotMonitor()


async def enhanced_error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """향상된 오류 처리"""
    bot_monitor.log_error()

    error_info = {
        "error": str(context.error),
        "type": type(context.error).__name__,
        "time": datetime.datetime.now().isoformat(),
        "user_id": None,
        "chat_id": None,
        "message_text": None,
    }

    if update:
        if hasattr(update, 'effective_user') and update.effective_user:
            error_info["user_id"] = update.effective_user.id
        if hasattr(update, 'effective_chat') and update.effective_chat:
            error_info["chat_id"] = update.effective_chat.id
        if hasattr(update, 'message') and update.message and update.message.text:
            error_info["message_text"] = update.message.text[:100]

    print(f"❌ 오류 발생: {error_info['error']}")
    print(f"   타입: {error_info['type']}")
    print(f"   시간: {error_info['time']}")
    if error_info["user_id"]:
        print(f"   사용자: {error_info['user_id']}")

    traceback.print_exc()

    if update and hasattr(update, 'callback_query') and update.callback_query:
        try:
            await update.callback_query.answer("❗ 오류가 발생했습니다.", show_alert=True)
        except Exception:
            pass

    critical_errors = ["DatabaseError", "MemoryError", "ConnectionError"]
    if any(err in str(context.error) for err in critical_errors):
        for admin_id in config.ADMINS:
            try:
                await context.bot.send_message(
                    chat_id=admin_id,
                    text=f"🚨 심각한 오류 발생!\n타입: {error_info['type']}\n시간: {error_info['time'][:19]}"
                )
            except Exception:
                pass


async def health_check(context: ContextTypes.DEFAULT_TYPE):
    """봇 상태 점검"""
    try:
        stats = bot_monitor.get_stats()

        if stats["memory_mb"] > 500:
            print(f"⚠️ 높은 메모리 사용량: {stats['memory_mb']}MB")

            for admin_id in config.ADMINS:
                try:
                    await context.bot.send_message(
                        chat_id=admin_id,
                        text=f"⚠️ 메모리 사용량 경고\n현재: {stats['memory_mb']}MB"
                    )
                except Exception:
                    pass

        print(f"💊 상태 점검 - 메시지: {stats['messages']}, 사용자: {stats['users']}, 메모리: {stats['memory_mb']}MB")

    except Exception as e:
        print(f"❌ 상태 점검 오류: {e}")


async def database_maintenance(context: ContextTypes.DEFAULT_TYPE):
    """데이터베이스 유지보수 (PVP 제한 정리 + 경매장 만료 처리)"""
    try:
        deleted_count = database.cleanup_old_pvp_limits(days=7)
        if deleted_count > 0:
            print(f"🗑️ 오래된 PVP 제한 기록 {deleted_count}개 정리")

        expired_count = auction.cleanup_expired_auctions()
        if expired_count > 0:
            print(f"🏪 만료된 경매 아이템 {expired_count}개 정리")

    except Exception as e:
        print(f"❌ 데이터베이스 유지보수 오류: {e}")
