# -*- coding: utf-8 -*-
"""
NAGSI Fishing Bot - 진입점 (entry point).

이 파일을 직접 실행하면(`python fishing9.py`) 다른 모든 `fishing_*.py` 모듈과
레거시 독립 시스템(`field_boss_system`, `legendary_pet_system`,
`buff_system_telegram`)을 임포트해서 텔레그램 봇을 구동한다. 원본은 11000줄이
넘는 단일 파일이었는데, 그 안의 핸들러 등록 함수/메인 루프만 남기고 나머지는
도메인별 모듈로 옮겼다. 이 파일이 실행 가능한 메인 스크립트라는 점은
그대로 유지한다.

버그 수정 메모 (원본 "파트 9"에서 발견된 문제들):
1. 토큰/관리자 ID에 실제 값이 하드코딩된 `os.getenv()` 기본값으로 들어있던
   보안 문제는 fishing_config.py에서 이미 제거했다. 이 파일은 그 값을
   재정의하지 않고 fishing_config.TOKEN/ADMINS/DB_FILE을 그대로 쓴다.
2. `validate_configuration()`의 토큰/관리자 검증은 fishing_config.validate_config()와
   중복이라 거기에 위임하고, DB 쓰기 권한 확인만 이 파일에 남긴다.
3. `register_extended_admin_commands()`(/펫삭제, /장비삭제, /인벤토리초기화,
   /사용자초기화, /밴)가 원본 main()에서 호출되지 않아 죽은 코드였다.
   여기서는 register_admin_commands() 다음에 호출해서 살린다.
4. 콜백 핸들러 등록 시 원본은 `button_handler`/`button_handler_part6`/
   `button_handler_part7` 세 개를 따로 등록했지만, 그중 6→7 연결 코드가
   없어 7은 죽은 코드였다(자세한 내용은 fishing_callbacks.py,
   fishing_auction.py 문서 참고). 지금은 그 셋을 하나로 합친
   `fishing_callbacks.button_handler` 하나만 등록한다.
5. `ad_confirm_callback`이 원본에서 register_callback_handlers와
   register_message_handlers 양쪽에 (들여쓰기 오류로) 중복 등록되어
   있었다. 여기서는 올바른 우선순위 위치에 한 번만 등록한다.
6. 원본의 `error_handler`(기본형)와 `setup_periodic_jobs`/`periodic_maintenance`는
   둘 다 main()에서 한 번도 호출되지 않는 죽은 코드라 포팅하지 않았다.
   실제로 쓰이는 쪽(`enhanced_error_handler`, `setup_advanced_jobs`)만 남긴다.
"""

import asyncio
import signal
import sys

import nest_asyncio
from telegram.ext import ApplicationBuilder, CallbackQueryHandler, MessageHandler, filters

import buff_system_telegram
import field_boss_system
import legendary_pet_system

import fishing_admin as admin
import fishing_ads as ads
import fishing_auction as auction
import fishing_callbacks as callbacks
import fishing_commands as commands
import fishing_config as config
import fishing_crypto as crypto
import fishing_database as database
import fishing_handlers as handlers
import fishing_monitor as monitor
import fishing_state as state
import fishing_utils as utils

nest_asyncio.apply()


# =============================================================================
# 설정 검증 및 안전장치
# =============================================================================

def validate_configuration():
    """실전 운영을 위한 설정 검증 (토큰/관리자 검증은 fishing_config.validate_config()에 위임)"""
    errors = []
    warnings = []

    if not config.validate_config():
        errors.append("❌ 봇 토큰 또는 관리자 ID가 설정되지 않았습니다! BOT_TOKEN/ADMIN_IDS 환경변수를 확인하세요.")

    try:
        with open(config.DB_FILE, 'a'):
            pass
    except PermissionError:
        errors.append(f"❌ 데이터베이스 파일 '{config.DB_FILE}' 쓰기 권한이 없습니다!")

    if not utils.PSUTIL_AVAILABLE:
        warnings.append("⚠️ psutil 모듈이 없습니다. 시스템 정보 명령어가 제한됩니다.")

    return errors, warnings


def setup_signal_handlers():
    """시그널 핸들러 설정 (우아한 종료)"""
    def signal_handler(sig, frame):
        print(f"\n🛑 시그널 {sig} 수신됨. 봇을 안전하게 종료합니다...")
        sys.exit(0)

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)


# =============================================================================
# 핸들러 등록 (MessageHandler 사용 - 한글 명령어 지원)
# =============================================================================

def register_user_commands(application):
    """일반 사용자 명령어 등록"""
    user_commands = [
        # 기본 게임 명령어
        (r"^/낚시$", commands.fishing),
        (r"^/판매", commands.sell_command),
        (r"^/인벤토리$", commands.inventory),
        (r"^/도감$", commands.encyclopedia),
        (r"^/장비$", commands.equipment),
        (r"^/랭킹$", commands.ranking),
        (r"^/내정보$", commands.myinfo),
        (r"^/레벨$", commands.level_info),
        (r"^/상점$", commands.store_command),

        # 펫 시스템
        (r"^/펫상자$", commands.petbox_command),
        (r"^/펫$", commands.pet_command),
        (r"^/펫합성$", commands.pet_fusion_command),
        (r"^/펫합성 ", commands.pet_fusion_execute_command),

        # 기타 시스템
        (r"^/칭호$", commands.title_command),
        (r"^/전투$", commands.pvp_command),
        (r"^/송금$", commands.transfer_command),
        (r"^/경매장$", commands.auction_command),

        # 정보 명령어
        (r"^/도움말$", handlers.help_command),
        (r"^/help$", handlers.help_command),
        (r"^/start$", handlers.help_command),
        (r"^/초신성소유자$", handlers.supernova_owners_command),
        (r"^/서버상태$", handlers.status_command),
        (r"^/내통계$", handlers.mystats_command),
        (r"^/장비상태$", handlers.equipment_status_command),
        (r"^/일일보너스$", handlers.daily_bonus_command),
        (r"^/광고$", commands.show_ad_command),

        # 암호화폐 명령어
        (r"^/코인$", crypto.crypto_main_command),
        (r"^/코인매수\s", crypto.crypto_buy_command),
        (r"^/코인매도\s", crypto.crypto_sell_command),
    ]

    for pattern, handler in user_commands:
        application.add_handler(MessageHandler(filters.Regex(pattern), handler))


def register_admin_commands(application):
    """관리자 전용 명령어 등록"""
    admin_commands = [
        # 채팅방 관리
        (r"^/승인$", admin.approve_chat),
        (r"^/해제$", admin.disapprove_chat),
        (r"^/목록$", admin.approved_list_command),

        # 시스템 관리
        (r"^/공지$", admin.announcement_command),
        (r"^/디엠$", admin.dm_broadcast_command),
        (r"^/점검$", admin.maintenance_on),
        (r"^/끝$", admin.maintenance_off),

        # 사용자 관리
        (r"^/코인지급$", admin.coin_give_command),
        (r"^/코인회수$", admin.coin_remove_command),
        (r"^/칭호지급", admin.title_give_command),

        # 개발자 도구
        (r"^/백업$", handlers.backup_command),
        (r"^/시스템정보$", handlers.sysinfo_command),
        (r"^/디버그사용자$", handlers.debug_user_command),

        # 암호화폐 관리자 명령어
        (r"^/상승\s", crypto.admin_price_up_command),
        (r"^/하락\s", crypto.admin_price_down_command),

        # 광고 관리자 명령어
        (r"^/광고등록\s+(.+)$", admin.register_ad_command),
        (r"^/광고리스트$", admin.ad_list_command),
        (r"^/광고삭제\s+(.+)$", admin.delete_ad_command),
        (r"^/광고정보\s+(.+)$", admin.ad_info_command),

        # 경고/벤 관련 명령어
        (r"^/경고$", admin.warn_user_command),
        (r"^/경고차감$", admin.unwarn_user_command),
        (r"^/벤해제$", admin.unban_user_command),

        # 펫 관리 명령어
        (r"^/펫지급", admin.pet_give_command),
        (r"^/펫제거", admin.pet_remove_command),
    ]

    for pattern, handler in admin_commands:
        application.add_handler(MessageHandler(filters.Regex(pattern), handler))


def register_callback_handlers(application):
    """콜백 핸들러 등록 (우선순위 순서)"""
    # 1. 송금 관련 (최고 우선순위)
    application.add_handler(
        CallbackQueryHandler(commands.transfer_callback, pattern=r"^transfer_(confirm|cancel)_")
    )

    # 2. 광고 확인 콜백
    application.add_handler(
        CallbackQueryHandler(commands.ad_confirm_callback, pattern=r"^ad_confirm_")
    )

    # 3. 더미 콜백 (구분선 등)
    application.add_handler(
        CallbackQueryHandler(callbacks.handle_dummy_callback, pattern=r"^dummy$")
    )

    # 4. 메인 버튼 핸들러 (상점/장비/펫/판매/랭킹/도감/암호화폐/경매장 통합)
    application.add_handler(CallbackQueryHandler(callbacks.button_handler))


def register_message_handlers(application):
    """메시지 핸들러 등록 (맨 마지막에 등록)"""
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handlers.main_message_handler)
    )

    application.add_handler(
        MessageHandler(filters.COMMAND, handlers.handle_unknown_command)
    )


# =============================================================================
# 주기적 작업
# =============================================================================

def setup_advanced_jobs(application):
    """고급 주기적 작업 등록"""
    job_queue = application.job_queue

    job_queue.run_repeating(auction.send_auction_notifications, interval=3600, first=60, name="auction_cleanup")
    job_queue.run_repeating(monitor.database_maintenance, interval=21600, first=300, name="db_maintenance")
    job_queue.run_repeating(monitor.health_check, interval=1800, first=600, name="health_check")
    job_queue.run_repeating(crypto.update_crypto_prices, interval=60, first=10, name="crypto_price_update")


# =============================================================================
# 메인 실행 함수
# =============================================================================

async def main():
    """메인 실행 함수"""

    print("🌊" * 50)
    print("🎣 NAGSI Fishing Bot")
    print("🌊" * 50)
    print()

    print("🔍 설정 검증 중...")
    errors, warnings = validate_configuration()

    if errors:
        print("❌ 치명적 오류:")
        for error in errors:
            print(f"   {error}")
        print("\n설정을 수정한 후 다시 시작하세요.")
        return

    if warnings:
        print("⚠️ 경고사항:")
        for warning in warnings:
            print(f"   {warning}")
        print()

    print("✅ 설정 검증 완료")

    setup_signal_handlers()

    print("📁 데이터베이스 초기화 중...")
    try:
        database.init_db()
        ads.load_ads_from_db()
        ads.update_advertisements_table()
        print("✅ 데이터베이스 초기화 완료")
    except Exception as e:
        print(f"❌ 데이터베이스 오류: {e}")
        return

    print("🤖 봇 애플리케이션 생성 중...")
    try:
        application = ApplicationBuilder().token(config.TOKEN).build()
        print("✅ 봇 애플리케이션 생성 완료")
    except Exception as e:
        print(f"❌ 봇 생성 오류: {e}")
        return

    field_boss_system.initialize(state.users, config.DB_FILE, config.ADMINS, application)
    state.legendary_functions = legendary_pet_system.initialize(state.users, config.DB_FILE, config.ADMINS, application)
    buff_system_telegram.initialize(config.ADMINS, application)

    print("📋 핸들러 등록 중...")
    try:
        register_user_commands(application)
        print("  ✓ 사용자 명령어 등록 완료")

        register_admin_commands(application)
        admin.register_extended_admin_commands(application)
        print("  ✓ 관리자 명령어 등록 완료")

        register_callback_handlers(application)
        print("  ✓ 콜백 핸들러 등록 완료")

        register_message_handlers(application)
        print("  ✓ 메시지 핸들러 등록 완료")

        print("✅ 모든 핸들러 등록 완료")
    except Exception as e:
        print(f"❌ 핸들러 등록 오류: {e}")
        return

    print("⚙️ 시스템 서비스 설정 중...")
    application.add_error_handler(monitor.enhanced_error_handler)
    setup_advanced_jobs(application)
    print("✅ 시스템 서비스 설정 완료")

    print("\n" + "=" * 60)
    print("🚀 NAGSI Fishing Bot 실전 운영 시작!")
    print("=" * 60)
    print()
    print("📊 봇 정보:")
    print(f"  🤖 토큰: {config.TOKEN[:10]}...{config.TOKEN[-10:]}")
    print(f"  👨‍💼 관리자: {len(config.ADMINS)}명")
    print(f"  💾 데이터베이스: {config.DB_FILE}")
    print()
    print("🛑 봇을 중지하려면 Ctrl+C를 누르세요.")
    print("=" * 60)
    print()

    try:
        print("🟢 봇이 시작되었습니다! 사용자의 메시지를 기다리는 중...")
        await application.run_polling(
            drop_pending_updates=True,
            allowed_updates=["message", "callback_query"]
        )

    except KeyboardInterrupt:
        print("\n🛑 사용자에 의한 봇 중지 요청")

    except Exception as e:
        print(f"\n❌ 봇 실행 중 치명적 오류: {e}")
        try:
            for admin_id in config.ADMINS:
                await application.bot.send_message(
                    chat_id=admin_id,
                    text=f"🚨 봇 치명적 오류 발생!\n{str(e)[:200]}"
                )
        except Exception:
            pass

    finally:
        print("\n🔄 봇 종료 처리 중...")
        try:
            stats = monitor.bot_monitor.get_stats()
            print("📊 최종 통계:")
            print(f"   ⏰ 총 가동시간: {stats['uptime']}")
            print(f"   💬 처리 메시지: {stats['messages']:,}개")
            print(f"   👥 활성 사용자: {stats['users']:,}명")
            print(f"   ❌ 발생 오류: {stats['errors']:,}개")
            print(f"   💾 메모리 사용: {stats['memory_mb']}MB")

            await application.shutdown()
            print("✅ 봇이 안전하게 종료되었습니다.")
        except Exception as e:
            print(f"⚠️ 종료 처리 중 오류: {e}")

        print("\n🌊" * 30)
        print("🎣 NAGSI Fishing Bot 종료 완료")


def run_bot_safely():
    """이벤트 루프 충돌 방지 실행"""
    try:
        try:
            current_loop = asyncio.get_running_loop()
            if current_loop.is_running():
                print("🔄 기존 이벤트 루프에서 봇 실행")
                current_loop.create_task(main())
                return
        except RuntimeError:
            pass

        print("✅ 새로운 이벤트 루프 생성")
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        try:
            loop.run_until_complete(main())
        finally:
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                loop.close()
                print("✅ 이벤트 루프 안전 종료")
            except Exception as e:
                print(f"⚠️ 루프 종료 중 오류: {e}")

    except KeyboardInterrupt:
        print("\n👋 사용자에 의해 프로그램이 종료되었습니다.")

    except Exception as e:
        print("\n💥 치명적 시스템 오류 발생!")
        print(f"🔍 오류 내용: {e}")


if __name__ == "__main__":
    run_bot_safely()
