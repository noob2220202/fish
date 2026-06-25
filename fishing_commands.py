# -*- coding: utf-8 -*-
"""
NAGSI Fishing Bot - 플레이어용 명령어 핸들러 (낚시/판매/인벤토리/펫/PVP/경매/송금 등).

원본 fishing9.py의 "파트 4" 섹션은 플레이어 명령어와 관리자 명령어가 한
파일에 뒤섞여 있던 구간이다. 관리자 전용(`@admin_only`/관리자 ID 직접 체크)
핸들러는 fishing_admin.py로, 광고 시청 보상 등 적립/조회 DB 로직은
fishing_ads.py로 옮겼고, 여기에는 `@require_auth`가 붙은 일반 플레이어
명령어만 모았다.

`build_inventory_page`는 이 파일의 `inventory()` 명령어뿐 아니라 나중에
fishing_callbacks.py의 인벤토리 페이지 이동 버튼 콜백에서도 재사용되므로
(원본에서 Part 4가 Part 5에 정의된 이 함수를 호출하는 식으로 이미 의존하고
있었음), 의존 방향이 callbacks → commands 한 방향으로만 흐르도록 여기서
정의하고 콜백 쪽에서 가져다 쓴다.

`send_auction_notifications`(경매 만료 처리 잡)는 원본에 두 번 정의되어
있었다. 여기 있던 버전(파트4)은 `setup_advanced_jobs`가 실제로 등록하는
파트7의 더 완전한 버전(명시적 BEGIN/COMMIT 트랜잭션 포함)에 의해 그냥
덮어써지는 죽은 코드였으므로 포함하지 않았다 (살아있는 버전은
fishing_auction.py로 옮긴다).
"""

import datetime
import math
import random
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

import fishing_ads as ads
import fishing_auth as auth
import fishing_config as config
import fishing_database as database
import fishing_game as game
import fishing_state as state
import fishing_utils as utils


@auth.require_auth
async def fishing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """낚시 명령어"""
    try:
        user = database.get_user(update.effective_user.id, update.effective_user.username)
        database.log_activity(user["id"], "fishing")
        uid = user["id"]
        kb = [[InlineKeyboardButton("🎣 낚시하기", callback_data=utils.prefix_callback(uid, "fishing_go"))]]
        text = "<b>🎣 낚시 준비 완료!</b>\n아래 버튼을 눌러 낚시를 시작하세요."

        if update.callback_query:
            try:
                await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
            except Exception:
                await context.bot.send_message(chat_id=update.effective_chat.id, text=text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
        else:
            await update.effective_message.reply_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
    except Exception as e:
        print(f"낚시 명령어 오류: {e}")
        await update.effective_message.reply_text("❗ 낚시 준비 중 오류가 발생했습니다.")


@auth.require_auth
async def sell_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """판매 명령어 (개선된 등급별 판매 포함)"""
    try:
        user = database.get_user(update.effective_user.id, update.effective_user.username)
        uid = user["id"]
        args = context.args

        # 특정 등급 판매 (/판매 희귀)
        if args:
            target_rarity = args[0]
            if target_rarity in config.fish_names_by_rarity:
                inventory_list = user.get("inventory", [])
                fishes = [f for f in inventory_list if isinstance(f, dict) and f.get("rarity") == target_rarity]

                if not fishes:
                    await update.effective_message.reply_text(f"❗ 판매할 {target_rarity} 물고기가 없습니다.")
                    return

                total = sum(f.get("price", 0) for f in fishes)
                count = len(fishes)
                user["coin"] = user.get("coin", 0) + total
                user["total_gold_earned"] = user.get("total_gold_earned", 0) + total
                user["inventory"] = [f for f in inventory_list if not (isinstance(f, dict) and f.get("rarity") == target_rarity)]

                await update.effective_message.reply_text(f"💰 {target_rarity} 등급 {count}마리 → {total:,} 골드 획득!")
                database.save_user(user["id"])
                return
            else:
                await update.effective_message.reply_text("❗ 알 수 없는 등급입니다.")
                return

        inventory_list = user.get("inventory", [])
        if not inventory_list:
            await update.effective_message.reply_text("❗ 인벤토리가 비어 있습니다.")
            return

        text = "💰 <b>판매 메뉴</b>\n전체 판매 / 등급별 판매 / 개별 판매 중 선택하세요."
        kb = [
            [
                InlineKeyboardButton("💰 전체 판매하기", callback_data=utils.prefix_callback(uid, "sell_all")),
                InlineKeyboardButton("🐟 개별 판매하기", callback_data=utils.prefix_callback(uid, "sell_select"))
            ],
            [
                InlineKeyboardButton("⭐ 등급별 판매하기", callback_data=utils.prefix_callback(uid, "sell_by_rarity"))
            ]
        ]
        await update.effective_message.reply_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
    except Exception as e:
        print(f"판매 명령어 오류: {e}")
        await update.effective_message.reply_text("❗ 판매 메뉴 로드 중 오류가 발생했습니다.")


def build_inventory_page(user: dict, page: int):
    """인벤토리 페이지 구성 (안전한 접근)"""
    try:
        inv = user.get("inventory", [])
        if not isinstance(inv, list):
            inv = []

        total_items = len(inv)
        items_per_page = 100
        total_pages = max(1, math.ceil(total_items / items_per_page)) if total_items > 0 else 1
        page = max(1, min(page, total_pages))

        start = (page - 1) * items_per_page
        end = start + items_per_page

        lines = []
        for i, fish in enumerate(inv[start:end], start=start + 1):
            if isinstance(fish, dict):
                name = fish.get("name", "알 수 없는 물고기")
                rarity = fish.get("rarity", "일반")
                price = fish.get("price", 0)
                lines.append(f"{i}) {name} ({rarity}) - {price:,}골드")

        text = "<b>📦 인벤토리</b>\n" + f"페이지 {page}/{total_pages}\n" + "━━━━━━━━━━━━━━━━━\n"

        if lines:
            text += "\n".join(lines)
        else:
            text += "인벤토리가 비어있습니다."

        text += "\n━━━━━━━━━━━━━━━━━"

        keyboard_buttons = []
        if page > 1:
            keyboard_buttons.append(InlineKeyboardButton("◀ 이전 페이지", callback_data=utils.prefix_callback(user["id"], f"inv_page_{page-1}")))
        if page < total_pages:
            keyboard_buttons.append(InlineKeyboardButton("다음 페이지 ▶", callback_data=utils.prefix_callback(user["id"], f"inv_page_{page+1}")))

        keyboard = InlineKeyboardMarkup([keyboard_buttons]) if keyboard_buttons else None
        return text, keyboard
    except Exception as e:
        print(f"인벤토리 페이지 생성 오류: {e}")
        return "❗ 인벤토리 로드 오류", None


@auth.require_auth
async def inventory(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """인벤토리 명령어"""
    try:
        user = database.get_user(update.effective_user.id, update.effective_user.username)
        inventory_list = user.get("inventory", [])

        if not inventory_list:
            await update.effective_message.reply_text("❗ 인벤토리가 비어 있습니다.")
            return

        text, keyboard = build_inventory_page(user, 1)
        await update.effective_message.reply_text(text, reply_markup=keyboard, parse_mode="HTML")
    except Exception as e:
        print(f"인벤토리 명령어 오류: {e}")
        await update.effective_message.reply_text("❗ 인벤토리 로드 중 오류가 발생했습니다.")


@auth.require_auth
async def encyclopedia(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """도감 명령어 (보스 물고기 포함)"""
    try:
        user = database.get_user(update.effective_user.id, update.effective_user.username)
        uid = user["id"]
        kb = [
            [
                InlineKeyboardButton("일반 📘", callback_data=utils.prefix_callback(uid, "dic_일반")),
                InlineKeyboardButton("희귀 📗", callback_data=utils.prefix_callback(uid, "dic_희귀"))
            ],
            [
                InlineKeyboardButton("전설 📙", callback_data=utils.prefix_callback(uid, "dic_전설")),
                InlineKeyboardButton("신화 📕", callback_data=utils.prefix_callback(uid, "dic_신화"))
            ],
            [
                InlineKeyboardButton("초월 📒", callback_data=utils.prefix_callback(uid, "dic_초월")),
                InlineKeyboardButton("초신성 📔", callback_data=utils.prefix_callback(uid, "dic_초신성"))
            ],
            [
                InlineKeyboardButton("보스 👑", callback_data=utils.prefix_callback(uid, "dic_보스"))
            ]
        ]
        text = "📖 도감\n원하는 희귀도를 선택하세요."
        await update.effective_message.reply_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
    except Exception as e:
        print(f"도감 명령어 오류: {e}")
        await update.effective_message.reply_text("❗ 도감 로드 중 오류가 발생했습니다.")


@auth.require_auth
async def equipment(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """장비 명령어 (미끼 시스템 포함)"""
    try:
        user = database.get_user(update.effective_user.id, update.effective_user.username)
        uid = user["id"]

        equipment_data = user.get("equipment", {"rod": "나무 낚싯대", "bait": None})
        current_rod = equipment_data.get("rod", "나무 낚싯대")
        current_bait = equipment_data.get("bait", None)

        text = f"<b>🔧 현재 장비</b>\n낚싯대: {current_rod}"
        if current_bait:
            text += f"\n지렁이(미끼): {current_bait}"
        else:
            text += "\n지렁이(미끼): 장착 안 함"

        text += "\n━━━━━━━━━━━━━━━━━\n장비 변경 및 판매를 선택하세요."
        kb = [
            [InlineKeyboardButton("낚싯대 변경", callback_data=utils.prefix_callback(uid, "change_rod"))],
            [InlineKeyboardButton("지렁이 변경", callback_data=utils.prefix_callback(uid, "change_bait"))],
            [InlineKeyboardButton("장비 판매", callback_data=utils.prefix_callback(uid, "sell_equipment"))]
        ]
        await update.effective_message.reply_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
        database.save_user(user["id"])
    except Exception as e:
        print(f"장비 명령어 오류: {e}")
        await update.effective_message.reply_text("❗ 장비 정보 로드 중 오류가 발생했습니다.")


@auth.require_auth
async def ranking(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """랭킹 명령어"""
    try:
        if not state.users:
            await update.effective_message.reply_text("❗ 사용자 정보가 없습니다!")
            return

        text = "🏆 <b>랭킹 메뉴</b>\n어떤 랭킹을 보시겠습니까?"
        kb = [
            [
                InlineKeyboardButton("1) 🏅 레벨 랭킹", callback_data="rank_level"),
                InlineKeyboardButton("2) 🐟 물고기수 랭킹", callback_data="rank_fish")
            ],
            [
                InlineKeyboardButton("3) 💰 코인 랭킹", callback_data="rank_coin")
            ]
        ]
        await update.effective_message.reply_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
    except Exception as e:
        print(f"랭킹 명령어 오류: {e}")
        await update.effective_message.reply_text("❗ 랭킹 정보 로드 중 오류가 발생했습니다.")


@auth.require_auth
async def myinfo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """내정보 명령어 (PVP 전적 포함)"""
    try:
        user = database.get_user(update.effective_user.id, update.effective_user.username)
        disp_title = config.get_display_title(user)

        pvp_count = user.get("pvp_count", 0)
        pvp_win = user.get("pvp_win", 0)
        pvp_lose = user.get("pvp_lose", 0)

        if pvp_count > 0:
            win_rate = round(pvp_win / pvp_count * 100, 2)
        else:
            win_rate = 0.0

        text = (
            "━━━━━━━━━━━━━\n"
            "🎣 NAGSI Fishing Card\n"
            "━━━━━━━━━━━━━\n"
            f"🔖 태그: {user.get('tag', '@Unknown')}\n"
            f"📈 레벨: {user.get('level', 1):,}\n"
            f"🎖 칭호: {disp_title}\n"
            f"💰 코인: {user.get('coin', 0):,} 골드\n"
            "━━━━━━━━━━━━━\n"
            f"누적 낚시 횟수: {user.get('fishing_count', 0):,}회\n"
            "━━━━━━━━━━━━━\n"
            f"🏆 PVP 전적: {pvp_win:,}승/{pvp_lose:,}패 (승률: {win_rate}%)\n"
            "━━━━━━━━━━━━━\n"
            "🌊 최고의 낚시꾼이 되어보세요!"
        )
        await update.effective_message.reply_text(text, parse_mode="HTML")
        database.save_user(user["id"])
    except Exception as e:
        print(f"내정보 명령어 오류: {e}")
        await update.effective_message.reply_text("❗ 사용자 정보 로드 중 오류가 발생했습니다.")


@auth.require_auth
async def level_info(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """레벨 정보 명령어"""
    try:
        user = database.get_user(update.effective_user.id, update.effective_user.username)
        lvl = user.get("level", 1)
        xp = user.get("xp", 0)
        need_xp = config.level_requirements.get(lvl + 1, 0) - xp if lvl < 200 else 0
        disp_title = config.get_display_title(user)

        text = (
            "━━━━━━━━━━━━━━━━━━\n"
            "📈 레벨 정보\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"🔖 현재 레벨: {lvl:,}\n"
            f"⚡ 현재 경험치: {xp:,}\n"
            f"🎯 다음 레벨까지: {need_xp:,} XP\n"
            f"📊 누적 낚시 횟수: {user.get('fishing_count', 0):,} 회\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"🎖 칭호: {disp_title}\n"
            "🌊 계속 도전하세요!"
        )
        await update.effective_message.reply_text(text, parse_mode="HTML")
        database.save_user(user["id"])
    except Exception as e:
        print(f"레벨 정보 명령어 오류: {e}")
        await update.effective_message.reply_text("❗ 레벨 정보 로드 중 오류가 발생했습니다.")


@auth.require_auth
async def store_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """상점 명령어 (확장된 카테고리)"""
    try:
        user = database.get_user(update.effective_user.id, update.effective_user.username)
        uid = user["id"]
        text = "🛒 상점\n구매할 카테고리를 선택하세요."
        keyboard = [
            [InlineKeyboardButton("🎣 낚싯대", callback_data=utils.prefix_callback(uid, "store_rods"))],
            [InlineKeyboardButton("🪱 지렁이", callback_data=utils.prefix_callback(uid, "store_baits"))],
            [InlineKeyboardButton("⚔️ 펫 장비", callback_data=utils.prefix_callback(uid, "store_pet_equipment"))],
            [InlineKeyboardButton("✨ 특수 아이템", callback_data=utils.prefix_callback(uid, "store_special_items"))]
        ]
        await update.effective_message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="HTML")
    except Exception as e:
        print(f"상점 명령어 오류: {e}")
        await update.effective_message.reply_text("❗ 상점 로드 중 오류가 발생했습니다.")


# =============================================================================
# 펫 관련 명령어들
# =============================================================================

@auth.require_auth
async def petbox_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """펫상자 명령어"""
    try:
        user = database.get_user(update.effective_user.id, update.effective_user.username)
        uid = user["id"]

        text = "<b>🎁 펫 뽑기 상자</b>\n구매할 상자를 선택하세요."
        kb = []
        for box_name, info in config.pet_box_info.items():
            label = f"{box_name} ({info['price']:,}골드)"
            kb.append([InlineKeyboardButton(label, callback_data=utils.prefix_callback(uid, f"buy_petbox_{box_name}"))])

        await update.effective_message.reply_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
    except Exception as e:
        print(f"펫상자 명령어 오류: {e}")
        await update.effective_message.reply_text("❗ 펫상자 정보 로드 중 오류가 발생했습니다.")


@auth.require_auth
async def pet_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """펫 명령어"""
    try:
        user = database.get_user(update.effective_user.id, update.effective_user.username)
        uid = user["id"]

        equipped_str = "없음"
        pet_equipped = user.get("pet_equipped")
        if pet_equipped and isinstance(pet_equipped, dict):
            eq = pet_equipped
            equipped_str = f"[{eq.get('rarity', '일반')}] {eq.get('name', '이름없음')} (Lv.{eq.get('level', 1)})"

        text = (
            "<b>🐾 펫 관리</b>\n"
            f"현재 장착 중인 펫: {equipped_str}\n"
            "━━━━━━━━━━━━━━━━━\n"
            "아래에서 원하는 작업을 선택하세요."
        )
        kb = [
            [InlineKeyboardButton("장착", callback_data=utils.prefix_callback(uid, "pet_equip"))],
            [InlineKeyboardButton("레벨", callback_data=utils.prefix_callback(uid, "pet_level"))],
            [InlineKeyboardButton("먹이", callback_data=utils.prefix_callback(uid, "pet_feed"))],
            [InlineKeyboardButton("전투 정보", callback_data=utils.prefix_callback(uid, "pet_pvp_info"))],
            [InlineKeyboardButton("장비", callback_data=utils.prefix_callback(uid, "pet_equipment_manage"))]
        ]
        await update.effective_message.reply_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
    except Exception as e:
        print(f"펫 명령어 오류: {e}")
        await update.effective_message.reply_text("❗ 펫 정보 로드 중 오류가 발생했습니다.")


# =============================================================================
# 펫 합성 명령어들
# =============================================================================

@auth.require_auth
async def pet_fusion_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """펫 합성 가이드 명령어"""
    try:
        user = database.get_user(update.effective_user.id, update.effective_user.username)
        pets = user.get("pets_owned", [])

        if len(pets) < 3:
            await update.effective_message.reply_text("❗ 펫 합성을 위해서는 최소 3마리의 펫이 필요합니다.")
            return

        text = (
            "<b>🔮 펫 합성</b>\n"
            "같은 등급 3마리를 합성하여 상위 등급 펫을 획득할 수 있습니다.\n"
            "━━━━━━━━━━━━━━━━━\n"
            "<b>합성 규칙:</b>\n"
            "• 일반 3마리 → 희귀 (성공률 80%, 비용 500만골드)\n"
            "• 희귀 3마리 → 전설 (성공률 80%, 비용 800만골드)\n"
            "• 전설 3마리 → 신화 (성공률 80%, 비용 1500만골드)\n"
            "• 신화 3마리 → 초월 (성공률 80%, 비용 3000만골드)\n"
            "• 초월 5마리 → 초신성 (성공률 100%, 비용 1억골드)\n"
            "━━━━━━━━━━━━━━━━━\n"
            "⚠️ 실패시 모든 재료 펫이 소멸됩니다!\n"
            "\n사용법: /펫합성 [등급] 명령어로 합성하세요.\n"
            "예: /펫합성 일반"
        )

        await update.effective_message.reply_text(text, parse_mode="HTML")
    except Exception as e:
        print(f"펫 합성 가이드 오류: {e}")
        await update.effective_message.reply_text("❗ 펫 합성 정보 로드 중 오류가 발생했습니다.")


@auth.require_auth
async def pet_fusion_execute_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """펫 합성 실행 명령어 (MessageHandler 대응)"""
    try:
        # MessageHandler로 처리되므로 직접 파싱
        message_text = update.message.text
        parts = message_text.split(maxsplit=1)

        if len(parts) < 2:
            await update.effective_message.reply_text("⚠️ 사용법: /펫합성 [등급]\n예: /펫합성 일반")
            return

        target_rarity = parts[1]
        user = database.get_user(update.effective_user.id, update.effective_user.username)
        fusion_rules = {
            "일반": {"required": 3, "target": "희귀", "success_rate": 80, "cost": 5000000},
            "희귀": {"required": 3, "target": "전설", "success_rate": 80, "cost": 8000000},
            "전설": {"required": 3, "target": "신화", "success_rate": 80, "cost": 15000000},
            "신화": {"required": 3, "target": "초월", "success_rate": 80, "cost": 30000000},
            "초월": {"required": 5, "target": "초신성", "success_rate": 80, "cost": 100000000},
        }

        if target_rarity not in fusion_rules:
            await update.effective_message.reply_text("❗ 합성 가능한 등급: 일반, 희귀, 전설, 신화, 초월, 초신성")
            return

        rule = fusion_rules[target_rarity]

        # 해당 등급 펫 확인
        pets_owned = user.get("pets_owned", [])
        same_rarity_pets = [p for p in pets_owned if isinstance(p, dict) and p.get("rarity") == target_rarity]

        if len(same_rarity_pets) < rule["required"]:
            await update.effective_message.reply_text(
                f"❗ {target_rarity} 등급 펫이 {rule['required']}마리 필요합니다. "
                f"(현재: {len(same_rarity_pets)}마리)"
            )
            return

        # 코인 확인
        if user.get("coin", 0) < rule["cost"]:
            await update.effective_message.reply_text(f"❗ 합성 비용이 부족합니다. 필요: {rule['cost']:,}골드")
            return

        # 초신성 펫 소유권 확인
        if rule["target"] == "초신성":
            available_supernovas = [name for name, owner in state.supernova_pet_owners.items() if owner is None]
            if not available_supernovas:
                await update.effective_message.reply_text("❗ 현재 소유 가능한 초신성 펫이 없습니다.")
                return
            chosen_supernova = random.choice(available_supernovas)

        # 합성 실행
        user["coin"] = user.get("coin", 0) - rule["cost"]

        # 재료 펫 제거
        material_pets = same_rarity_pets[:rule["required"]]
        for pet in material_pets:
            if pet in user["pets_owned"]:
                user["pets_owned"].remove(pet)

        # 성공/실패 판정
        success_roll = random.randint(1, 100)
        success = success_roll <= rule["success_rate"]

        if success:
            # 합성 성공
            if rule["target"] == "초신성":
                new_pet = game.get_random_pet("초신성")
                # 초신성은 무제한이므로 랜덤으로 선택
                supernova_names = ["아톰", "라", "호루스", "세트", "아누비스"]
                new_pet["name"] = random.choice(supernova_names)
            elif rule["target"] == "레전드":
                new_pet = game.get_random_pet("레전드")
                new_pet["name"] = "포세이돈"
            else:
                new_pet = game.get_random_pet(rule["target"])

            user["pets_owned"].append(new_pet)
            database.save_user(user["id"])

            result_msg = (
                f"✨ <b>합성 성공!</b>\n"
                f"━━━━━━━━━━━━━━━━━\n"
                f"소모된 펫: {target_rarity} 등급 {rule['required']}마리\n"
                f"합성 비용: {rule['cost']:,}골드\n"
                f"━━━━━━━━━━━━━━━━━\n"
                f"🎉 새로운 펫 획득!\n"
                f"[{new_pet['rarity']}] {new_pet['name']} (Lv.{new_pet['level']})"
            )

            if rule["target"] == "레전드":
                result_msg += "\n👑 축하합니다! 레전드 펫 '포세이돈'의 유일한 소유자가 되었습니다!\n🔱 포세이돈의 특수 능력을 확인해보세요!"
        else:
            # 합성 실패
            database.save_user(user["id"])
            result_msg = (
                f"💔 <b>합성 실패...</b>\n"
                f"━━━━━━━━━━━━━━━━━\n"
                f"소모된 펫: {target_rarity} 등급 {rule['required']}마리\n"
                f"합성 비용: {rule['cost']:,}골드\n"
                f"━━━━━━━━━━━━━━━━━\n"
                f"❌ 모든 재료가 소멸되었습니다...\n"
                f"성공률: {rule['success_rate']}% (롤: {success_roll})"
            )

        await update.effective_message.reply_text(result_msg, parse_mode="HTML")
    except Exception as e:
        print(f"펫 합성 실행 오류: {e}")
        await update.effective_message.reply_text("❗ 펫 합성 중 오류가 발생했습니다.")


# =============================================================================
# PVP 명령어 (일일 제한 적용 + 작업 취소 메커니즘)
# =============================================================================

@auth.require_auth
async def pvp_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """PVP 전투 명령어"""
    try:
        replied = update.message.reply_to_message
        if not replied:
            await update.message.reply_text("⚠️ 전투할 대상에게 답장 형태로 /전투 명령을 보내세요.")
            return

        attacker_id = update.effective_user.id
        defender_id = replied.from_user.id

        attacker = database.get_user(attacker_id, update.effective_user.username)
        defender = database.get_user(defender_id, replied.from_user.username)

        # 전투 가능 여부 체크
        can_fight, message = game.can_start_pvp(attacker, defender_id)
        if not can_fight:
            await update.message.reply_text(message)
            return

        # 전투 생성
        success, result_msg, fight_id = game.create_pvp_battle(attacker, defender)
        if not success:
            await update.message.reply_text(result_msg)
            return

        # 전투 결과를 5분 후에 실행하도록 스케줄링
        job = context.job_queue.run_once(
            do_pvp_result,
            when=300,  # 5분 = 300초
            data={"fight_id": fight_id, "attacker_id": attacker_id, "defender_id": defender_id}
        )

        # 작업 추적
        state.pending_pvp_jobs[fight_id] = job

        database.save_user(attacker["id"])
        await update.message.reply_text(result_msg, parse_mode="HTML")

    except Exception as e:
        print(f"PVP 명령어 오류: {e}")
        await update.message.reply_text("❗ 전투 요청 중 오류가 발생했습니다.")


async def do_pvp_result(context: ContextTypes.DEFAULT_TYPE):
    """PVP 결과 콜백 (5분 후 실행)"""
    try:
        job_data = context.job.data
        fight_id = job_data["fight_id"]
        attacker_id = job_data["attacker_id"]
        defender_id = job_data["defender_id"]

        # 작업 추적에서 제거
        state.pending_pvp_jobs.pop(fight_id, None)

        attacker = database.get_user(attacker_id)
        defender = database.get_user(defender_id)

        result_msg = game.execute_pvp_battle(fight_id, attacker, defender)

        # 결과를 양쪽 모두에게 전송
        for user_id in [attacker_id, defender_id]:
            try:
                await context.bot.send_message(chat_id=user_id, text=result_msg, parse_mode="HTML")
            except Exception as e:
                print(f"PVP 결과 전송 실패 ({user_id}): {e}")

        # 사용자 데이터 저장
        database.save_user(attacker_id)
        database.save_user(defender_id)

    except Exception as e:
        print(f"PVP 결과 처리 오류: {e}")
        # 작업 추적에서 제거
        fight_id = context.job.data.get("fight_id")
        if fight_id:
            state.pending_pvp_jobs.pop(fight_id, None)


# =============================================================================
# 경매장 명령어
# =============================================================================

@auth.require_auth
async def auction_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """경매장 명령어"""
    try:
        user = database.get_user(update.effective_user.id, update.effective_user.username)
        uid = user["id"]

        text = (
            "<b>🏪 경매장</b>\n"
            "플레이어 간 아이템 거래를 할 수 있습니다.\n"
            "━━━━━━━━━━━━━━━━━\n"
            "아래에서 원하는 메뉴를 선택하세요."
        )

        kb = [
            [InlineKeyboardButton("📦 등록하기", callback_data=utils.prefix_callback(uid, "auction_register"))],
            [
                InlineKeyboardButton("📋 목록보기", callback_data=utils.prefix_callback(uid, "auction_list")),
                InlineKeyboardButton("📊 내 거래", callback_data=utils.prefix_callback(uid, "auction_my_trades"))
            ]
        ]

        await update.effective_message.reply_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
    except Exception as e:
        print(f"경매장 명령어 오류: {e}")
        await update.effective_message.reply_text("❗ 경매장 로드 중 오류가 발생했습니다.")


# =============================================================================
# 칭호 명령어
# =============================================================================

@auth.require_auth
async def title_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """칭호 명령어"""
    try:
        user = database.get_user(update.effective_user.id, update.effective_user.username)
        current_title = user.get("equipped_title") or config.get_system_title(user.get("level", 1))
        system_ttl = config.get_system_title(user.get("level", 1))
        custom_titles = user.get("custom_titles", set())
        custom_list = sorted(list(custom_titles)) if custom_titles else []

        lines = []
        lines.append(f"현재 레벨 기반 칭호: {system_ttl}")
        lines.append(f"현재 장착 중인 칭호: {current_title}")
        lines.append("━━━━━━━━━━━━━━━━━")
        lines.append("보유중인 커스텀 칭호 리스트:")

        if not custom_list:
            lines.append("(없음)")
        else:
            for i, t in enumerate(custom_list, start=1):
                lines.append(f"{i}. {t}")

        text = "<b>나의 칭호</b>\n" + "\n".join(lines)
        kb = []
        for i in range(len(custom_list)):
            kb.append([InlineKeyboardButton(f"{i+1}번 칭호 장착", callback_data=utils.prefix_callback(user["id"], f"equip_title_{i+1}"))])

        markup = InlineKeyboardMarkup(kb) if kb else None
        await update.effective_message.reply_text(text, reply_markup=markup, parse_mode="HTML")
    except Exception as e:
        print(f"칭호 명령어 오류: {e}")
        await update.effective_message.reply_text("❗ 칭호 정보 로드 중 오류가 발생했습니다.")


# =============================================================================
# 송금 명령어
# =============================================================================

@auth.require_auth
async def transfer_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """송금 명령어"""
    try:
        replied = update.message.reply_to_message
        if not replied:
            await update.message.reply_text("⚠️ 송금할 대상 메시지에 답장으로 /송금 명령을 보내주세요.")
            return

        sender_id = update.effective_user.id
        receiver_telegram = replied.from_user
        if receiver_telegram.id == sender_id:
            await update.message.reply_text("⚠️ 자신에게는 송금할 수 없습니다.")
            return

        state.pending_amounts[sender_id] = receiver_telegram.id
        await update.message.reply_text("💸 얼마를 송금하시겠습니까?")
    except Exception as e:
        print(f"송금 명령어 오류: {e}")
        await update.message.reply_text("❗ 송금 요청 중 오류가 발생했습니다.")


async def transfer_amount_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """송금 금액 입력 핸들러"""
    try:
        sender_id = update.effective_user.id
        if sender_id not in state.pending_amounts:
            return

        try:
            amount = int(update.message.text.strip())
            if amount <= 0:
                raise ValueError()
        except ValueError:
            await update.message.reply_text("⚠️ 올바른 금액을 입력해주세요.")
            return

        sender = database.get_user(sender_id)
        if sender.get("coin", 0) < amount:
            state.pending_amounts.pop(sender_id, None)
            await update.message.reply_text("❗ 잔액이 부족합니다.")
            return

        receiver_id = state.pending_amounts.pop(sender_id)
        net = int(amount * 0.8)  # 20% 수수료
        tx_id = f"{sender_id}{receiver_id}{int(datetime.datetime.now().timestamp())}"
        state.pending_transfers[tx_id] = {
            "sender_id": sender_id,
            "receiver_id": receiver_id,
            "amount": amount,
            "net": net
        }

        receiver = database.get_user(receiver_id)
        text = (
            f"📨 @{receiver.get('tag', 'Unknown')}님께 {amount:,}골드를 송금하시겠습니까?\n"
            f"(수수료 20% 제외 → {net:,}골드 수령)"
        )
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ 예", callback_data=f"transfer_confirm_{tx_id}"),
            InlineKeyboardButton("❌ 아니오", callback_data=f"transfer_cancel_{tx_id}")
        ]])
        await update.message.reply_text(text, reply_markup=kb)
    except Exception as e:
        print(f"송금 금액 처리 오류: {e}")
        await update.message.reply_text("❗ 송금 처리 중 오류가 발생했습니다.")


async def transfer_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """송금 확인/취소 콜백"""
    query = update.callback_query
    try:
        data = query.data

        if data.startswith("transfer_cancel_"):
            tx_id = data.split("transfer_cancel_", 1)[1]
            state.pending_transfers.pop(tx_id, None)
            await query.edit_message_text("❌ 송금이 취소되었습니다.")
            return

        if data.startswith("transfer_confirm_"):
            tx_id = data.split("transfer_confirm_", 1)[1]
            tx = state.pending_transfers.get(tx_id)
            if not tx:
                await query.edit_message_text("⚠️ 유효하지 않은 요청입니다.")
                return

            sender = database.get_user(tx["sender_id"])
            receiver = database.get_user(tx["receiver_id"])
            amount, net = tx["amount"], tx["net"]

            if sender.get("coin", 0) < amount:
                state.pending_transfers.pop(tx_id, None)
                await query.edit_message_text("❗ 잔액 부족으로 송금에 실패했습니다.")
                return

            sender["coin"] = sender.get("coin", 0) - amount
            receiver["coin"] = receiver.get("coin", 0) + net

            database.record_transfer(sender["id"], receiver["id"], amount, net)

            database.save_user(sender["id"])
            database.save_user(receiver["id"])
            state.pending_transfers.pop(tx_id, None)

            text = (
                f"💰 송금 완료!\n"
                f"{sender.get('tag', 'Unknown')} → {receiver.get('tag', 'Unknown')}\n"
                f"보낸 금액: {amount:,}골드\n"
                f"받은 금액: {net:,}골드\n"
                f"수수료: {amount-net:,}골드"
            )
            await query.edit_message_text(text)
    except Exception as e:
        print(f"송금 콜백 오류: {e}")
        try:
            await query.answer("❗ 송금 처리 중 오류가 발생했습니다.", show_alert=True)
        except Exception:
            pass


# =============================================================================
# 광고 시청 명령어
# =============================================================================

@auth.require_auth
async def show_ad_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """"/광고" 명령어 - 사용자가 광고 시청 (진짜 전달 방식)"""
    user_id = update.effective_user.id

    if not ads.can_view_ad(user_id):
        remaining_time = 7200 - (time.time() - state.ad_cooldowns[user_id])
        hours = int(remaining_time // 3600)
        minutes = int((remaining_time % 3600) // 60)

        await update.effective_message.reply_text(
            f"⏰ 광고 시청은 2시간에 한 번만 가능합니다.\n"
            f"남은 시간: {hours}시간 {minutes}분"
        )
        return

    if not state.ad_list:
        await update.effective_message.reply_text("📺 현재 시청 가능한 광고가 없습니다.")
        return

    ad_result = ads.get_random_ad()
    if not ad_result:
        await update.effective_message.reply_text("❗ 광고를 불러오는 중 오류가 발생했습니다.")
        return

    ad_name, ad_data = ad_result

    try:
        original_chat_id = ad_data.get('original_chat_id')
        original_message_id = ad_data.get('original_message_id')

        if original_chat_id and original_message_id:
            try:
                await context.bot.forward_message(
                    chat_id=user_id,
                    from_chat_id=original_chat_id,
                    message_id=original_message_id
                )
                print(f"광고 전달 성공: {ad_name}")

            except Exception as forward_error:
                print(f"전달 실패, 텍스트로 대체: {forward_error}")
                await update.effective_user.send_message(
                    f"📺 광고\n\n{ad_data['content']}"
                )
        else:
            await update.effective_user.send_message(
                f"📺 광고\n\n{ad_data['content']}"
            )

        keyboard = [[InlineKeyboardButton("✅ 광고를 확인했습니다", callback_data=f"ad_confirm_{ad_name}")]]
        reply_markup = InlineKeyboardMarkup(keyboard)

        confirm_msg = await update.effective_user.send_message(
            "📺 위 광고를 확인하셨나요?",
            reply_markup=reply_markup
        )

        reward_type, reward_value, reward_desc = ads.generate_ad_reward()
        state.pending_ad_confirmations[user_id] = {
            "ad_name": ad_name,
            "reward_type": reward_type,
            "reward_value": reward_value,
            "reward_desc": reward_desc,
            "message_id": confirm_msg.message_id
        }

        await update.effective_message.reply_text("📺 광고가 개인 DM으로 전달되었습니다!")

    except Exception as e:
        print(f"광고 전송 오류: {e}")
        await update.effective_message.reply_text("❗ 광고 전송 중 오류가 발생했습니다. DM을 허용했는지 확인해주세요.")


async def ad_confirm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """광고 확인 버튼 콜백"""
    query = update.callback_query
    user_id = query.from_user.id

    if user_id not in state.pending_ad_confirmations:
        await query.answer("❗ 광고 확인 정보를 찾을 수 없습니다.", show_alert=True)
        return

    ad_info = state.pending_ad_confirmations[user_id]
    ad_name = ad_info["ad_name"]
    reward_type = ad_info["reward_type"]
    reward_value = ad_info["reward_value"]
    reward_desc = ad_info["reward_desc"]

    # 사용자 정보 가져오기
    user = database.get_user(user_id)

    # 보상 지급 (코인만)
    user["coin"] = user.get("coin", 0) + reward_value
    database.save_user(user_id)

    # 광고 조회수 업데이트
    ads.update_ad_views(ad_name)

    # 쿨다운 설정
    state.ad_cooldowns[user_id] = time.time()

    # 기록 저장
    ads.log_ad_view(user_id, ad_name, reward_type, reward_desc)

    # 대기 목록에서 제거
    del state.pending_ad_confirmations[user_id]

    # 보상 알림
    await query.edit_message_text(
        f"🎉 광고 시청 완료!\n\n"
        f"💰 보상: {reward_desc}\n"
        f"⏰ 다음 광고는 2시간 후에 시청 가능합니다."
    )

    await query.answer("보상을 받았습니다!")
