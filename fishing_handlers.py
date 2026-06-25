# -*- coding: utf-8 -*-
"""
NAGSI Fishing Bot - 통합 메시지 핸들러 및 기타 명령어 (원본 "파트 8" 구간).

버그 수정 메모:
1. 원본 `main_message_handler`는 관리자 ID가 보낸 후속 메시지를
   `admin_followup()`로만 처리했다. 그런데 펫삭제/장비삭제/인벤토리초기화/
   사용자초기화 입력을 받는 `admin_followup_extended()`는 fishing_admin.py
   쪽 메모에서도 확인했듯 원본 어디서도 호출되지 않는 죽은 함수였다
   (정의만 되어 있었음). `register_extended_admin_commands()`가
   `main()`에서 호출되지 않아 그 명령어들을 시작할 방법조차 없었던 것과
   같은 뿌리의 문제다. 두 가지를 모두 연결해야 기능이 끝까지 동작하므로,
   여기서는 더 넓은 범위를 처리하는 `admin_followup_extended()`를 호출한다
   (내부적으로 기존 `admin_followup()` 처리를 먼저 수행하므로 동작은
   상위 호환).
2. 원본에 두 번 정의된 `error_handler`/`enhanced_error_handler` 중
   `main()`이 실제로 `application.add_error_handler()`에 등록한 것은
   `enhanced_error_handler`뿐이었다 (BotMonitor 통계를 갱신하는 버전).
   `error_handler`는 한 번도 등록되지 않는 죽은 코드였으므로 포함하지
   않았다. `enhanced_error_handler`는 BotMonitor 인스턴스에 의존하므로
   fishing_monitor.py로 옮긴다.
3. `setup_periodic_jobs()`/`periodic_maintenance()`도 `main()`에서 한 번도
   호출되지 않는 죽은 코드였다 (실제로 등록되는 것은 `setup_advanced_jobs()`/
   `database_maintenance()`). 둘 다 제외했다.
4. psutil 가용성 체크(`PSUTIL_AVAILABLE`)는 원본에서 파트 8과 파트 9에
   걸쳐 동일한 try/except 블록이 두 번 복붙되어 있었다. fishing_utils.py에
   `get_system_stats()`/`get_memory_usage_mb()`로 한 곳에 모아두고 여기서는
   그것만 가져다 쓴다.
"""

import datetime
import json
import os
import shutil

from telegram import Update
from telegram.ext import ContextTypes

import fishing_admin as admin
import fishing_auction as auction
import fishing_auth as auth
import fishing_commands as commands
import fishing_config as config
import fishing_database as database
import fishing_game as game
import fishing_state as state
import fishing_utils as utils


async def main_message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """메인 메시지 핸들러 - 명령어가 아닌 모든 텍스트 처리"""
    if await auth.check_maintenance(update, context):
        return

    user_id = update.effective_user.id
    message_text = update.message.text.strip() if update.message and update.message.text else ""

    # 1. 관리자 후속 메시지 처리 (최우선)
    if user_id in config.ADMINS:
        handled = await admin.admin_followup_extended(update, context)
        if handled:
            return

    # 2. 경매장 가격 입력 처리
    if user_id in state.pending_auction_price_input:
        handled = await auction.handle_auction_price_input(update, context)
        if handled:
            return

    # 3. 송금 금액 입력 처리
    if user_id in state.pending_amounts:
        await commands.transfer_amount_handler(update, context)
        return

    # 4. 펫 합성 등급 입력 처리
    if message_text.startswith("/펫합성 "):
        await commands.pet_fusion_execute_command(update, context)
        return

    # 5. 기타 명령어들은 각각의 핸들러로 전달
    # (이미 별도 핸들러로 등록된 명령어들은 여기 도달하지 않음)


async def handle_unknown_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """알 수 없는 명령어 처리"""
    if await auth.check_maintenance(update, context):
        return

    message_text = update.message.text if update.message and update.message.text else ""
    if message_text.startswith("/"):
        await update.message.reply_text(
            "❓ 알 수 없는 명령어입니다.\n"
            "사용 가능한 명령어를 확인하려면 /도움말 을 입력하세요."
        )


@auth.require_auth
async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """도움말 명령어"""
    help_text = (
        "<b>🎣 NAGSI Fishing Bot 명령어 가이드</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "\n<b>🎮 기본 게임</b>\n"
        "/낚시 - 물고기 낚기\n"
        "/인벤토리 - 보유 물고기 확인\n"
        "/판매 - 물고기 판매\n"
        "/내정보 - 내 정보 카드\n"
        "/레벨 - 레벨 및 경험치 정보\n"
        "\n<b>📖 정보 확인</b>\n"
        "/도감 - 물고기 도감 (보스 포함)\n"
        "/랭킹 - 각종 랭킹\n"
        "/칭호 - 칭호 관리\n"
        "\n<b>🛒 상점 시스템</b>\n"
        "/상점 - 낚싯대/미끼/펫장비/특수아이템\n"
        "/펫상자 - 펫 뽑기 상자\n"
        "/장비 - 낚싯대/미끼 관리\n"
        "\n<b>🐾 펫 시스템</b>\n"
        "/펫 - 펫 관리 (장착/레벨/먹이/장비)\n"
        "/펫합성 - 펫 합성 가이드\n"
        "/펫합성 [등급] - 펫 합성 실행\n"
        "\n<b>⚔️ PVP 시스템</b>\n"
        "/전투 - 펫 PVP 전투 (답장으로)\n"
        "※ 동일 상대와 하루 3회 제한\n"
        "\n<b>🏪 경매장</b>\n"
        "/경매장 - 플레이어간 거래\n"
        "※ 펫/칭호 등록 및 구매\n"
        "\n<b>💰 경제 시스템</b>\n"
        "/송금 - 골드 송금 (답장으로)\n"
        "※ 수수료 20%\n"
        "\n<b>🔥 특별 기능</b>\n"
        "• 보스 물고기: 0.1% 확률 등장\n"
        "• 초신성 펫: 전체 5명만 소유 가능\n"
        "• 펫 장비: 무기/방어구/액세서리\n"
        "• 세트 효과: 같은 등급 3부위 +10%\n"
        "\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "💡 대부분의 기능은 버튼 메뉴로 이용할 수 있습니다!"
    )

    await update.effective_message.reply_text(help_text, parse_mode="HTML")


@auth.require_auth
async def supernova_owners_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """초신성 펫 소유자 확인 명령어"""
    owners_info = database.get_supernova_owners_list()

    text = (
        "<b>👑 초신성 펫 소유자 현황</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
    )

    for pet_name, owner_id in owners_info.items():
        if owner_id:
            try:
                owner = database.get_user(owner_id)
                text += f"🌟 {pet_name}: {owner.get('tag', '알 수 없음')}\n"
            except Exception:
                text += f"🌟 {pet_name}: 알 수 없는 사용자\n"
        else:
            text += f"⭐ {pet_name}: 미소유\n"

    text += (
        "\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "💫 각 초신성 펫은 전체에서 단 한 명만 소유할 수 있습니다!"
    )

    await update.effective_message.reply_text(text, parse_mode="HTML")


@auth.require_auth
async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """서버 상태 확인 명령어"""
    total_users = len(state.users)
    total_pets_owned = sum(len(user.get("pets_owned", [])) for user in state.users.values())
    total_fishing_count = sum(user.get("fishing_count", 0) for user in state.users.values())
    total_pvp_battles = sum(user.get("pvp_count", 0) for user in state.users.values())

    auction_stats = database.get_auction_statistics()
    supernova_owned = sum(1 for owner_id in state.supernova_pet_owners.values() if owner_id is not None)

    text = (
        "<b>📊 NAGSI Fishing Bot 서버 상태</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "\n<b>👥 사용자 통계</b>\n"
        f"총 사용자 수: {total_users:,}명\n"
        f"총 낚시 횟수: {total_fishing_count:,}회\n"
        f"총 PVP 전투: {total_pvp_battles:,}회\n"
        "\n<b>🐾 펫 통계</b>\n"
        f"보유 중인 총 펫: {total_pets_owned:,}마리\n"
        f"초신성 펫 소유: {supernova_owned}/5마리\n"
        "\n<b>🏪 경매장 통계</b>\n"
        f"현재 등록 아이템: {auction_stats['current_items']:,}개\n"
        f"총 거래 건수: {auction_stats['total_trades']:,}건\n"
        f"총 거래 금액: {auction_stats['total_volume']:,}골드\n"
        "\n<b>🔧 시스템 상태</b>\n"
        f"점검 모드: {'🔴 활성화' if state.maintenance_mode else '🟢 정상'}\n"
        f"봇 상태: 🟢 정상 운영\n"
        "\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "⚡ 모든 시스템이 정상 작동 중입니다!"
    )

    await update.effective_message.reply_text(text, parse_mode="HTML")


@auth.require_auth
async def mystats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """내 상세 통계 명령어"""
    user = database.get_user(update.effective_user.id, update.effective_user.username)

    total_fish = sum(len(fish_list) for fish_list in config.fish_names_by_rarity.values())
    collected_fish = len(user.get("collection", set()))
    collection_rate = (collected_fish / total_fish * 100) if total_fish > 0 else 0

    boss_defeats = sum(user.get("boss_fish_caught", {}).values())

    pets_owned = len(user.get("pets_owned", []))
    pet_equipped = user.get("pet_equipped")
    highest_pet_level = 0
    if user.get("pets_owned"):
        highest_pet_level = max(pet.get("level", 1) for pet in user["pets_owned"])

    pvp_count = user.get("pvp_count", 0)
    win_rate = (user.get("pvp_win", 0) / pvp_count * 100) if pvp_count > 0 else 0

    total_earned = user.get("total_gold_earned", 0)
    current_coin = user.get("coin", 0)

    special_items = user.get("special_items_used", {})
    stat_resets = special_items.get("stat_reset", 0)
    winrate_resets = special_items.get("winrate_reset", 0)

    text = (
        f"<b>📈 {user.get('tag', '@Unknown')} 님의 상세 통계</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "\n<b>🎣 낚시 통계</b>\n"
        f"총 낚시 횟수: {user.get('fishing_count', 0):,}회\n"
        f"도감 완성도: {collection_rate:.1f}% ({collected_fish}/{total_fish})\n"
        f"보스 격퇴: {boss_defeats:,}회\n"
        "\n<b>📊 레벨 정보</b>\n"
        f"현재 레벨: {user.get('level', 1):,}\n"
        f"현재 경험치: {user.get('xp', 0):,}\n"
        f"칭호: {config.get_display_title(user)}\n"
        "\n<b>🐾 펫 통계</b>\n"
        f"보유 펫 수: {pets_owned:,}마리\n"
        f"최고 펫 레벨: Lv.{highest_pet_level}\n"
    )

    if pet_equipped:
        pet_name = pet_equipped.get("name", "이름없음")
        pet_rarity = pet_equipped.get("rarity", "일반")
        pet_level = pet_equipped.get("level", 1)
        text += f"장착 펫: [{pet_rarity}] {pet_name} (Lv.{pet_level})\n"
    else:
        text += "장착 펫: 없음\n"

    text += (
        f"\n<b>⚔️ PVP 전적</b>\n"
        f"총 전투: {pvp_count:,}회\n"
        f"승리: {user.get('pvp_win', 0):,}회\n"
        f"패배: {user.get('pvp_lose', 0):,}회\n"
        f"승률: {win_rate:.1f}%\n"
        "\n<b>💰 경제 활동</b>\n"
        f"현재 보유 골드: {current_coin:,}\n"
        f"누적 획득 골드: {total_earned:,}\n"
        "\n<b>🛠️ 아이템 사용</b>\n"
        f"스탯 초기화권: {stat_resets:,}회\n"
        f"승률 초기화권: {winrate_resets:,}회\n"
        "\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "🎯 낚시왕을 향해 달려보세요!"
    )

    await update.effective_message.reply_text(text, parse_mode="HTML")


@auth.require_auth
async def equipment_status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """장비 상태 확인 명령어"""
    user = database.get_user(update.effective_user.id, update.effective_user.username)

    current_rod = user.get("equipment", {}).get("rod", "나무 낚싯대")
    current_bait = user.get("equipment", {}).get("bait", None)

    pet_equipment = user.get("pet_equipment", {})
    weapon = pet_equipment.get("weapon")
    armor = pet_equipment.get("armor")
    accessory = pet_equipment.get("accessory")

    text = (
        "<b>🔧 현재 장비 상태</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "\n<b>🎣 낚시 장비</b>\n"
        f"낚싯대: {current_rod}\n"
    )

    if current_bait:
        bait_info = config.baits.get(current_bait, {})
        success_bonus = bait_info.get("success_bonus", 0)
        text += f"미끼: {current_bait} (+{success_bonus}% 성공률)\n"
    else:
        text += "미끼: 장착 안 함\n"

    text += "\n<b>⚔️ 펫 장비</b>\n"

    if user.get("pet_equipped"):
        pet = user["pet_equipped"]
        pet_name = pet.get("name", "이름없음")
        pet_rarity = pet.get("rarity", "일반")
        pet_level = pet.get("level", 1)
        text += f"장착 펫: [{pet_rarity}] {pet_name} (Lv.{pet_level})\n\n"

        if weapon:
            weapon_name = weapon.get("name", "알 수 없음")
            weapon_rarity = weapon.get("rarity", "일반")
            text += f"🗡️ 무기: {weapon_name} ({weapon_rarity})\n"
        else:
            text += "🗡️ 무기: 장착 안 함\n"

        if armor:
            armor_name = armor.get("name", "알 수 없음")
            armor_rarity = armor.get("rarity", "일반")
            text += f"🛡️ 방어구: {armor_name} ({armor_rarity})\n"
        else:
            text += "🛡️ 방어구: 장착 안 함\n"

        if accessory:
            accessory_name = accessory.get("name", "알 수 없음")
            accessory_rarity = accessory.get("rarity", "일반")
            text += f"💎 액세서리: {accessory_name} ({accessory_rarity})\n"
        else:
            text += "💎 액세서리: 장착 안 함\n"

        weapon_grade = weapon.get('rarity') if weapon else None
        armor_grade = armor.get('rarity') if armor else None
        accessory_grade = accessory.get('rarity') if accessory else None

        if weapon_grade and armor_grade and accessory_grade and weapon_grade == armor_grade == accessory_grade:
            text += f"\n✨ 세트 효과 활성화! ({weapon_grade} 세트: 모든 스탯 +10%)\n"

        total_attack = game.calculate_pet_total_attack(user, pet)
        total_hp = game.calculate_pet_total_hp(user, pet)
        total_agility = game.calculate_pet_total_agility(user, pet)
        combat_power = (total_attack * 200) + (total_hp * 1000) + (total_agility * 200)

        text += (
            f"\n<b>📊 최종 전투력</b>\n"
            f"공격력: {total_attack} | 체력: {total_hp} | 민첩성: {total_agility}\n"
            f"총 전투력: {combat_power:,}"
        )
    else:
        text += "펫이 장착되어 있지 않습니다.\n"

    text += "\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

    await update.effective_message.reply_text(text, parse_mode="HTML")


@auth.require_auth
async def daily_bonus_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """일일 보너스 명령어"""
    user = database.get_user(update.effective_user.id, update.effective_user.username)

    last_bonus = user.get("last_daily_bonus")
    today = datetime.date.today().isoformat()

    if last_bonus == today:
        await update.effective_message.reply_text(
            "❗ 오늘 이미 일일 보너스를 받으셨습니다.\n"
            "내일 다시 받을 수 있습니다!"
        )
        return

    bonus_amount = user.get("level", 1) * 1000  # 레벨당 1000골드
    user["coin"] = user.get("coin", 0) + bonus_amount
    user["last_daily_bonus"] = today

    database.save_user(user["id"])

    await update.effective_message.reply_text(
        f"🎁 일일 보너스 지급!\n"
        f"💰 {bonus_amount:,}골드 획득\n"
        f"💳 현재 잔액: {user['coin']:,}골드\n\n"
        f"🌟 레벨이 높을수록 더 많은 보너스를 받을 수 있습니다!"
    )


@auth.admin_only
async def backup_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """데이터 백업 명령어 (관리자 전용)"""
    try:
        backup_time = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_filename = f"fishbot_backup_{backup_time}.db"

        shutil.copy2(config.DB_FILE, backup_filename)

        user_count = len(state.users)

        await update.effective_message.reply_text(
            f"✅ 백업 완료!\n"
            f"📁 파일명: {backup_filename}\n"
            f"👥 백업된 사용자 수: {user_count:,}명\n"
            f"📅 백업 시간: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        )

    except Exception as e:
        await update.effective_message.reply_text(f"❌ 백업 실패: {str(e)}")


@auth.admin_only
async def sysinfo_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """시스템 정보 명령어 (관리자 전용)"""
    if not utils.PSUTIL_AVAILABLE:
        await update.effective_message.reply_text("❗ psutil 모듈이 설치되지 않았습니다.")
        return

    try:
        stats = utils.get_system_stats()
        db_size = os.path.getsize(config.DB_FILE) / 1024 / 1024  # MB

        text = (
            "<b>🖥️ 시스템 정보</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"\n<b>💻 시스템 리소스</b>\n"
            f"CPU 사용률: {stats['cpu_percent']:.1f}%\n"
            f"메모리 사용률: {stats['memory_percent']:.1f}%\n"
            f"디스크 사용률: {stats['disk_percent']:.1f}%\n"
            f"\n<b>🤖 봇 프로세스</b>\n"
            f"봇 메모리 사용량: {stats['bot_memory_mb']:.1f} MB\n"
            f"데이터베이스 크기: {db_size:.1f} MB\n"
            f"\n<b>📊 데이터 통계</b>\n"
            f"로드된 사용자: {len(state.users):,}명\n"
            f"대기 중인 송금: {len(state.pending_transfers):,}건\n"
            f"대기 중인 PVP: {len(state.pending_pvps):,}건\n"
            f"경매 가격 입력 대기: {len(state.pending_auction_price_input):,}명\n"
            f"\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        )

        await update.effective_message.reply_text(text, parse_mode="HTML")

    except Exception as e:
        await update.effective_message.reply_text(f"❌ 시스템 정보 조회 실패: {str(e)}")


@auth.admin_only
async def debug_user_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """사용자 디버그 정보 (관리자 전용)"""
    replied = update.message.reply_to_message
    if not replied:
        await update.message.reply_text("⚠️ 대상 메시지에 답장으로 사용하세요.")
        return

    target_id = replied.from_user.id
    user = database.get_user(target_id, replied.from_user.username)

    debug_info = {
        "id": user.get("id"),
        "tag": user.get("tag"),
        "level": user.get("level"),
        "coin": user.get("coin"),
        "fishing_count": user.get("fishing_count"),
        "pets_count": len(user.get("pets_owned", [])),
        "inventory_count": len(user.get("inventory", [])),
        "pvp_stats": f"{user.get('pvp_win', 0)}승 {user.get('pvp_lose', 0)}패",
        "equipment": user.get("equipment", {}),
        "pet_equipped": user.get("pet_equipped", {}).get("name", "없음") if user.get("pet_equipped") else "없음"
    }

    debug_text = f"🔍 사용자 디버그 정보:\n```json\n{json.dumps(debug_info, indent=2, ensure_ascii=False)}\n```"

    await update.message.reply_text(debug_text, parse_mode="Markdown")
