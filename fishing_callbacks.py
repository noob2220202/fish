# -*- coding: utf-8 -*-
"""
NAGSI Fishing Bot - 인라인 버튼 콜백 핸들러 (상점/장비/펫/판매/랭킹/도감/암호화폐).

원본 fishing9.py에서는 이 내용이 `button_handler`(파트 5)와
`button_handler_part6`(파트 6 앞부분, 경매 이전)로 나뉘어 있었고,
`button_handler`가 처리하지 못한 콜백을 마지막에 직접
`await button_handler_part6(update, context)`로 호출해 넘기는 구조였다.

경매장 관련 콜백(`auction_*`)은 원본에서 중복/충돌 버그가 많았던 구간이라
fishing_auction.py로 분리해서 거기서 가장 깨끗한 버전(원본 파트 7,
`button_handler_part7`)을 기준으로 다시 정리한다. 이 파일은 경매를 제외한
나머지 모든 버튼 콜백을 하나의 `button_handler`로 합치고, 여기서 처리되지
않은 콜백은 `fishing_auction.handle_auction_callback`으로 넘긴다.

원본에서 `button_handler_part6`는 끝까지 가도 `button_handler_part7`을
호출하는 코드가 없어서(grep으로 확인: 파트6→파트7 호출 자체가 없음),
경매장 등록/구매/조회 UI 전체가 텔레그램 콜백 등록 순서상 죽은 코드였다.
이 파일 + fishing_auction.py 조합으로 그 연결을 실제로 완성한다.

코인(암호화폐) 콜백(`crypto_detail_*`/`crypto_portfolio`/`crypto_back`)은
실제 표시 로직이 fishing_crypto.py에 있으므로 여기서는 라우팅만 한다.

`build_inventory_page`는 fishing_commands.py가 정의를 소유하며 여기서는
가져다 쓴다 (의존 방향: callbacks → commands, 반대 방향은 없음).
"""

import datetime
import math
import random

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

import fishing_auction as auction
import fishing_auth as auth
import fishing_commands as commands
import fishing_config as config
import fishing_crypto as crypto
import fishing_database as database
import fishing_game as game
import fishing_state as state
import fishing_utils as utils


def get_store_menu(uid: int):
    """상점 메인 메뉴"""
    try:
        text = "🛒 상점\n구매할 카테고리를 선택하세요."
        keyboard = [
            [InlineKeyboardButton("🎣 낚싯대", callback_data=utils.prefix_callback(uid, "store_rods"))],
            [InlineKeyboardButton("🪱 지렁이", callback_data=utils.prefix_callback(uid, "store_baits"))],
            [InlineKeyboardButton("⚔️ 펫 장비", callback_data=utils.prefix_callback(uid, "store_pet_equipment"))],
            [InlineKeyboardButton("✨ 특수 아이템", callback_data=utils.prefix_callback(uid, "store_special_items"))]
        ]
        return text, InlineKeyboardMarkup(keyboard)
    except Exception as e:
        print(f"상점 메뉴 생성 오류: {e}")
        return "❗ 상점 로드 오류", None


def build_pet_level_info(pet: dict):
    """펫 레벨 정보 UI"""
    try:
        if not isinstance(pet, dict):
            return "❗ 펫 정보가 올바르지 않습니다.", None

        pet_level = pet.get("level", 1)
        pet_xp = pet.get("xp", 0)

        next_level_xp = config.level_requirements.get(pet_level + 1, 0) if pet_level < 200 else 0
        need_xp = next_level_xp - pet_xp if pet_level < 200 else 0

        text = (
            f"🐾 펫 레벨 정보\n"
            f"이름: {pet.get('name', '이름없음')} (Lv.{pet_level})\n"
            f"경험치: {pet_xp:,}"
        )

        if pet_level < 200:
            text += f" / {next_level_xp:,}\n"
            text += f"다음 레벨까지: {need_xp:,} XP\n"
        else:
            text += " (만렙)\n"

        text += (
            "━━━━━━━━━━━━━━━━━\n"
            f"공격력: {pet.get('attack', 5)} / 체력: {pet.get('hp', 5)} / 민첩성: {pet.get('agility', 5)}\n"
            f"남은 스탯 포인트: {pet.get('stat_points', 0)}\n"
            "━━━━━━━━━━━━━━━━━\n"
            "스탯을 투자하세요."
        )

        kb = []
        if pet.get("stat_points", 0) > 0:
            kb.append([
                InlineKeyboardButton("공격력 +1", callback_data="pet_stat_attack"),
                InlineKeyboardButton("체력 +1", callback_data="pet_stat_hp"),
                InlineKeyboardButton("민첩성 +1", callback_data="pet_stat_agility")
            ])

        kb.append([InlineKeyboardButton("뒤로가기", callback_data="pet_back")])
        return text, InlineKeyboardMarkup(kb)
    except Exception as e:
        print(f"펫 레벨 정보 UI 생성 오류: {e}")
        return "❗ 펫 정보 로드 오류", None


def build_pet_feed_menu() -> InlineKeyboardMarkup:
    """펫 먹이 메뉴 (보스 물고기 + 전체 먹이 포함)"""
    try:
        kb = [
            [InlineKeyboardButton("🍖 전체 먹이주기", callback_data="pet_feed_all")],
            [InlineKeyboardButton("━━━━━━━━━━━━━━━━━", callback_data="dummy")],
            [InlineKeyboardButton("일반 (5경험치)", callback_data="pet_feed_rarity_일반")],
            [InlineKeyboardButton("희귀 (8경험치)", callback_data="pet_feed_rarity_희귀")],
            [InlineKeyboardButton("전설 (12경험치)", callback_data="pet_feed_rarity_전설")],
            [InlineKeyboardButton("신화 (17경험치)", callback_data="pet_feed_rarity_신화")],
            [InlineKeyboardButton("초월 (25경험치)", callback_data="pet_feed_rarity_초월")],
            [InlineKeyboardButton("초신성 (40경험치)", callback_data="pet_feed_rarity_초신성")],
            [InlineKeyboardButton("보스 (50경험치)", callback_data="pet_feed_rarity_보스")],
            [InlineKeyboardButton("뒤로가기", callback_data="pet_back")]
        ]
        return InlineKeyboardMarkup(kb)
    except Exception as e:
        print(f"펫 먹이 메뉴 생성 오류: {e}")
        return InlineKeyboardMarkup([[InlineKeyboardButton("오류 발생", callback_data="pet_back")]])


def build_pet_equip_page(user: dict, page: int):
    """펫 장착 페이지 구성"""
    try:
        pets = user.get("pets_owned", [])
        if not isinstance(pets, list):
            pets = []

        total_items = len(pets)
        items_per_page = 5
        total_pages = max(1, math.ceil(total_items / items_per_page)) if total_items > 0 else 1
        page = max(1, min(page, total_pages))

        start = (page - 1) * items_per_page
        end = start + items_per_page

        lines = ["<b>보유중인 펫 목록</b>\n(번호를 클릭하면 장착됩니다.)\n"]

        if total_items == 0:
            lines.append("보유한 펫이 없습니다.")
        else:
            for i, pet in enumerate(pets[start:end], start=start + 1):
                if isinstance(pet, dict):
                    rarity = pet.get("rarity", "일반")
                    name = pet.get("name", "이름없음")
                    level = pet.get("level", 1)
                    lines.append(f"{i}) [{rarity}] {name} (Lv.{level})")

        text = "\n".join(lines)

        kb = []
        for i in range(start, min(end, total_items)):
            pet_index = i + 1
            kb.append([InlineKeyboardButton(str(pet_index), callback_data=utils.prefix_callback(user["id"], f"do_pet_equip_{pet_index}"))])

        nav_buttons = []
        if page > 1:
            nav_buttons.append(InlineKeyboardButton("◀ 이전", callback_data=utils.prefix_callback(user["id"], f"pet_equip_page_{page-1}")))
        if page < total_pages:
            nav_buttons.append(InlineKeyboardButton("다음 ▶", callback_data=utils.prefix_callback(user["id"], f"pet_equip_page_{page+1}")))

        if nav_buttons:
            kb.append(nav_buttons)

        kb.append([InlineKeyboardButton("뒤로가기", callback_data=utils.prefix_callback(user["id"], "pet_back"))])

        return text, InlineKeyboardMarkup(kb)
    except Exception as e:
        print(f"펫 장착 페이지 생성 오류: {e}")
        return "❗ 펫 목록 로드 오류", None


def build_pet_equipment_menu(user: dict) -> tuple:
    """펫 장비 관리 메뉴"""
    try:
        pet = user.get("pet_equipped")
        if not pet or not isinstance(pet, dict):
            return "❗ 펫이 장착되어 있지 않습니다.", None

        equipment = user.get("pet_equipment", {})
        if not isinstance(equipment, dict):
            equipment = {}

        weapon = equipment.get("weapon")
        armor = equipment.get("armor")
        accessory = equipment.get("accessory")

        text = (
            f"<b>⚔️ 펫 장비 관리</b>\n"
            f"펫: [{pet.get('rarity', '일반')}] {pet.get('name', '이름없음')} (Lv.{pet.get('level', 1)})\n"
            "━━━━━━━━━━━━━━━━━\n"
            f"🗡️ 무기: {weapon.get('name', '장착 안 함') + ' (' + weapon.get('rarity', '') + ')' if weapon and isinstance(weapon, dict) else '장착 안 함'}\n"
            f"🛡️ 방어구: {armor.get('name', '장착 안 함') + ' (' + armor.get('rarity', '') + ')' if armor and isinstance(armor, dict) else '장착 안 함'}\n"
            f"💎 액세서리: {accessory.get('name', '장착 안 함') + ' (' + accessory.get('rarity', '') + ')' if accessory and isinstance(accessory, dict) else '장착 안 함'}\n"
        )

        weapon_grade = weapon.get('rarity') if weapon and isinstance(weapon, dict) else None
        armor_grade = armor.get('rarity') if armor and isinstance(armor, dict) else None
        accessory_grade = accessory.get('rarity') if accessory and isinstance(accessory, dict) else None

        if weapon_grade and armor_grade and accessory_grade and weapon_grade == armor_grade == accessory_grade:
            text += f"✨ 세트 효과 활성화! ({weapon_grade} 세트: +10%)\n"

        text += "━━━━━━━━━━━━━━━━━\n원하는 작업을 선택하세요."

        kb = [
            [InlineKeyboardButton("무기 변경", callback_data=utils.prefix_callback(user["id"], "equip_weapon"))],
            [InlineKeyboardButton("방어구 변경", callback_data=utils.prefix_callback(user["id"], "equip_armor"))],
            [InlineKeyboardButton("액세서리 변경", callback_data=utils.prefix_callback(user["id"], "equip_accessory"))],
            [InlineKeyboardButton("뒤로가기", callback_data=utils.prefix_callback(user["id"], "pet_back"))]
        ]

        return text, InlineKeyboardMarkup(kb)
    except Exception as e:
        print(f"펫 장비 메뉴 생성 오류: {e}")
        return "❗ 펫 장비 정보 로드 오류", None


def build_equipment_selection_menu(user: dict, equipment_type: str) -> tuple:
    """장비 선택 메뉴 (인벤토리 기반)"""
    try:
        equipment_inventory = user.get("pet_equipment_inventory", {})
        owned_equipment = equipment_inventory.get(equipment_type, [])

        type_names = {"weapon": "무기", "armor": "방어구", "accessory": "액세서리"}
        type_name = type_names.get(equipment_type, equipment_type)

        text = f"<b>{type_name} 선택</b>\n보유한 {type_name} 목록입니다.\n━━━━━━━━━━━━━━━━━"

        kb = []
        kb.append([InlineKeyboardButton(f"❌ {type_name} 해제", callback_data=utils.prefix_callback(user["id"], f"unequip_{equipment_type}"))])

        if not owned_equipment:
            text += f"\n보유한 {type_name}가 없습니다."
        else:
            text += f"\n총 {len(owned_equipment)}개 보유\n"
            for i, equipment in enumerate(owned_equipment):
                if isinstance(equipment, dict):
                    equipped = user.get("pet_equipment", {}).get(equipment_type)
                    is_equipped = (equipped and
                                   equipped.get("name") == equipment.get("name") and
                                   equipped.get("rarity") == equipment.get("rarity"))

                    equipped_mark = " ✅" if is_equipped else ""
                    kb.append([InlineKeyboardButton(
                        f"{equipment.get('name', '알 수 없음')} ({equipment.get('rarity', '일반')}){equipped_mark}",
                        callback_data=utils.prefix_callback(user["id"], f"do_equip_{equipment_type}_{i}")
                    )])

        kb.append([InlineKeyboardButton("뒤로가기", callback_data=utils.prefix_callback(user["id"], "pet_equipment_manage"))])

        return text, InlineKeyboardMarkup(kb)
    except Exception as e:
        print(f"장비 선택 메뉴 생성 오류: {e}")
        return "❗ 장비 목록 로드 오류", None


def build_pet_equipment_store_menu(uid: int) -> tuple:
    """펫 장비 상점 메뉴"""
    try:
        text = "<b>⚔️ 펫 장비 상점</b>\n구매할 장비 종류를 선택하세요."
        kb = [
            [InlineKeyboardButton("🗡️ 무기", callback_data=utils.prefix_callback(uid, "store_weapons"))],
            [InlineKeyboardButton("🛡️ 방어구", callback_data=utils.prefix_callback(uid, "store_armors"))],
            [InlineKeyboardButton("💎 액세서리", callback_data=utils.prefix_callback(uid, "store_accessories"))],
            [InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(uid, "store_back"))]
        ]
        return text, InlineKeyboardMarkup(kb)
    except Exception as e:
        print(f"펫 장비 상점 메뉴 생성 오류: {e}")
        return "❗ 상점 로드 오류", None


def build_equipment_type_store_menu(uid: int, equipment_type: str) -> tuple:
    """장비 타입별 상점 메뉴"""
    try:
        type_names = {"weapon": "무기", "armor": "방어구", "accessory": "액세서리"}
        type_emoji = {"weapon": "🗡️", "armor": "🛡️", "accessory": "💎"}

        type_name = type_names.get(equipment_type, equipment_type)
        emoji = type_emoji.get(equipment_type, "⚔️")

        text = f"<b>{emoji} {type_name} 상점</b>\n구매할 {type_name}를 선택하세요.\n━━━━━━━━━━━━━━━━━"

        kb = []
        equipment_data = config.pet_equipment_data.get(type_name, {})

        for rarity, info in equipment_data.items():
            if isinstance(info, dict):
                label = f"{info.get('name', '알 수 없음')} ({rarity})\n{info.get('price', 0):,}골드"
                kb.append([InlineKeyboardButton(label, callback_data=utils.prefix_callback(uid, f"buy_equipment_{equipment_type}_{rarity}"))])

        kb.append([InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(uid, "store_pet_equipment"))])

        return text, InlineKeyboardMarkup(kb)
    except Exception as e:
        print(f"장비 타입별 상점 메뉴 생성 오류: {e}")
        return "❗ 상점 로드 오류", None


def build_special_items_store_menu(uid: int) -> tuple:
    """특수 아이템 상점 메뉴"""
    try:
        text = (
            "<b>✨ 특수 아이템 상점</b>\n"
            "특별한 효과를 가진 아이템들입니다.\n"
            "━━━━━━━━━━━━━━━━━\n"
            "⚠️ 구매 즉시 사용됩니다!"
        )

        kb = []
        for item_name, info in config.special_shop_items.items():
            if isinstance(info, dict):
                label = f"{item_name}\n{info.get('price', 0):,}골드"
                kb.append([InlineKeyboardButton(label, callback_data=utils.prefix_callback(uid, f"buy_special_{item_name}"))])

        kb.append([InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(uid, "store_back"))])

        return text, InlineKeyboardMarkup(kb)
    except Exception as e:
        print(f"특수 아이템 상점 메뉴 생성 오류: {e}")
        return "❗ 상점 로드 오류", None


async def handle_dummy_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """더미 콜백 (구분선 등) 처리.

    원본에서 `pattern=r"^dummy$"`로 button_handler보다 먼저 등록되는
    전용 핸들러였다. 새 진입점에서도 동일하게 button_handler보다
    먼저 등록해야 한다.
    """
    query = update.callback_query
    if query.data == "dummy":
        await query.answer()
        return True
    return False


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """메인 인라인 버튼 핸들러 (경매장 콜백은 fishing_auction으로 위임)"""
    query = update.callback_query
    try:
        if await auth.check_maintenance(update, context):
            return

        data = query.data

        # 사용자 권한 체크
        if "|" in data:
            try:
                prefix, command = data.split("|", 1)
                expected_uid = int(prefix)
            except (ValueError, IndexError):
                await query.answer("잘못된 데이터입니다.", show_alert=True)
                return

            if query.from_user.id != expected_uid:
                await query.answer("이 버튼은 본인만 사용할 수 있습니다.", show_alert=True)
                return

            command = utils.get_original_data(expected_uid, command)
        else:
            command = data

        # =============================================================================
        # 칭호 / 인벤토리
        # =============================================================================

        if command.startswith("equip_title_"):
            user = database.get_user(query.from_user.id)
            try:
                idx_str = command.replace("equip_title_", "")
                idx = int(idx_str) - 1
                chosen = database.equip_custom_title_by_index(user, idx)
                if not chosen:
                    await query.answer("잘못된 칭호 번호입니다.", show_alert=True)
                    return
                database.save_user(user["id"])
                await query.edit_message_text(f"✅ '{chosen}' 칭호가 장착되었습니다!")
            except (ValueError, IndexError):
                await query.edit_message_text("⚠️ 칭호 장착 처리 중 오류가 발생했습니다!")
            return

        if command.startswith("inv_page_"):
            try:
                page = int(command.split("_")[-1])
            except ValueError:
                await query.answer("페이지 정보 오류", show_alert=True)
                return
            user = database.get_user(query.from_user.id)
            text, keyboard = commands.build_inventory_page(user, page)
            try:
                await query.edit_message_text(text, reply_markup=keyboard, parse_mode="HTML")
            except Exception:
                pass
            return

        # =============================================================================
        # 펫 상자 구매
        # =============================================================================

        if command.startswith("buy_petbox_"):
            user = database.get_user(query.from_user.id)
            box_name = command.replace("buy_petbox_", "")

            success, message, new_pet = game.open_pet_box(user, box_name)
            if success:
                database.save_user(user["id"])

            await query.edit_message_text(message, parse_mode="HTML")
            return

        # =============================================================================
        # 상점 관련 콜백들
        # =============================================================================

        if command == "store_rods":
            user = database.get_user(query.from_user.id)
            uid = user["id"]
            text = "<b>🛒 낚싯대 상점</b>\n구매할 낚싯대를 선택하세요.\n━━━━━━━━━━━━━━━━━"
            kb = []
            for rod, info in config.fishing_rods.items():
                if isinstance(info, dict):
                    owned_status = " ✅" if rod in user.get("rods_owned", []) else ""
                    label = f"🎣 {rod}{owned_status}\n    {info.get('가격', 0):,}골드 - {info.get('효과', '효과 없음')}"
                    kb.append([InlineKeyboardButton(label, callback_data=utils.prefix_callback(uid, f"pre_buy_rod_{rod}"))])
            kb.append([InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(uid, "store_back"))])
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
            return

        if command == "store_baits":
            user = database.get_user(query.from_user.id)
            uid = user["id"]
            text = "<b>🛒 지렁이(미끼) 상점</b>\n구매할 지렁이를 선택하세요.\n━━━━━━━━━━━━━━━━━"
            kb = []

            bait_mapping = {
                "평범한 지렁이": "b1",
                "붉은 혈지렁이": "b2",
                "고대 은지렁이": "b3",
                "마법사 지렁이": "b4",
                "차원의 꿈지렁이": "b5"
            }

            for bait_name, info in config.baits.items():
                if isinstance(info, dict):
                    owned_status = " ✅" if bait_name in user.get("baits_owned", []) else ""
                    label = f"🪱 {bait_name}{owned_status}\n    성공률 +{info.get('success_bonus', 0)}% / {info.get('price', 0):,}골드"
                    bait_key = bait_mapping.get(bait_name, bait_name.replace(" ", "_"))
                    kb.append([InlineKeyboardButton(label, callback_data=utils.prefix_callback(uid, f"buy_bait_{bait_key}"))])
            kb.append([InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(uid, "store_back"))])
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
            return

        if command == "store_pet_equipment":
            user = database.get_user(query.from_user.id)
            uid = user["id"]
            text, kb = build_pet_equipment_store_menu(uid)
            await query.edit_message_text(text, reply_markup=kb, parse_mode="HTML")
            return

        if command in ["store_weapons", "store_armors", "store_accessories"]:
            user = database.get_user(query.from_user.id)
            uid = user["id"]
            equipment_type = command.split("_")[1][:-1]  # weapons -> weapon, accessories -> accessorie
            if equipment_type == "accessorie":  # 오타 수정
                equipment_type = "accessory"
            text, kb = build_equipment_type_store_menu(uid, equipment_type)
            await query.edit_message_text(text, reply_markup=kb, parse_mode="HTML")
            return

        if command == "store_special_items":
            user = database.get_user(query.from_user.id)
            uid = user["id"]
            text, kb = build_special_items_store_menu(uid)
            await query.edit_message_text(text, reply_markup=kb, parse_mode="HTML")
            return

        if command.startswith("buy_special_"):
            user = database.get_user(query.from_user.id)
            item_name = command.replace("buy_special_", "")

            if item_name not in config.special_shop_items:
                await query.answer("❗ 존재하지 않는 아이템입니다.", show_alert=True)
                return

            item_info = config.special_shop_items[item_name]
            if not isinstance(item_info, dict):
                await query.answer("❗ 아이템 정보가 올바르지 않습니다.", show_alert=True)
                return

            cost = item_info.get("price", 0)

            if user.get("coin", 0) < cost:
                await query.answer("❗ 코인이 부족합니다!", show_alert=True)
                return

            if item_name == "스탯 초기화권":
                pet_equipped = user.get("pet_equipped")
                if not pet_equipped or not isinstance(pet_equipped, dict):
                    await query.answer("❗ 장착된 펫이 없습니다!", show_alert=True)
                    return

                attack = pet_equipped.get("attack", 5)
                hp = pet_equipped.get("hp", 5)
                agility = pet_equipped.get("agility", 5)
                total_stats = attack + hp + agility

                pet_rarity = pet_equipped.get("rarity", "일반")
                base_stats = 20 if pet_rarity == "초신성" else {"일반": 5, "희귀": 7, "전설": 9, "신화": 11, "초월": 13}.get(pet_rarity, 5)
                invested_points = total_stats - (base_stats * 3)

                pet_equipped["attack"] = base_stats
                pet_equipped["hp"] = base_stats
                pet_equipped["agility"] = base_stats
                pet_equipped["stat_points"] = pet_equipped.get("stat_points", 0) + invested_points

                user["coin"] = user.get("coin", 0) - cost

                if "special_items_used" not in user:
                    user["special_items_used"] = {"stat_reset": 0, "winrate_reset": 0}
                user["special_items_used"]["stat_reset"] = user["special_items_used"].get("stat_reset", 0) + 1

                database.save_user(user["id"])

                await query.edit_message_text(
                    f"✅ 스탯 초기화권 사용 완료!\n"
                    f"💰 비용: {cost:,}골드\n"
                    f"📊 회수된 스탯 포인트: {invested_points}개\n"
                    f"🐾 펫: [{pet_rarity}] {pet_equipped.get('name', '이름없음')}"
                )

            elif item_name == "승률 초기화권":
                user["pvp_win"] = 0
                user["pvp_lose"] = 0
                user["pvp_count"] = 0
                user["coin"] = user.get("coin", 0) - cost

                if "special_items_used" not in user:
                    user["special_items_used"] = {"stat_reset": 0, "winrate_reset": 0}
                user["special_items_used"]["winrate_reset"] = user["special_items_used"].get("winrate_reset", 0) + 1

                database.save_user(user["id"])

                await query.edit_message_text(
                    f"✅ 승률 초기화권 사용 완료!\n"
                    f"💰 비용: {cost:,}골드\n"
                    f"🏆 PVP 전적이 0승 0패로 초기화되었습니다."
                )

            return

        if command == "store_back":
            user = database.get_user(query.from_user.id)
            uid = user["id"]
            text, kb = get_store_menu(uid)
            await query.edit_message_text(text, reply_markup=kb, parse_mode="HTML")
            return

        # =============================================================================
        # 낚싯대 / 지렁이 구매
        # =============================================================================

        if command.startswith("pre_buy_rod_"):
            rod = command.replace("pre_buy_rod_", "")
            user = database.get_user(query.from_user.id)

            if rod not in config.fishing_rods:
                await query.answer("❗ 존재하지 않는 낚싯대입니다.", show_alert=True)
                return

            rod_info = config.fishing_rods[rod]
            if not isinstance(rod_info, dict):
                await query.answer("❗ 낚싯대 정보가 올바르지 않습니다.", show_alert=True)
                return

            cost = rod_info.get("가격", 0)
            if user.get("coin", 0) < cost:
                await query.answer("❗ 코인이 부족합니다!", show_alert=True)
                return

            if rod in user.get("rods_owned", []):
                await query.answer("❗ 이미 보유중인 낚싯대입니다!", show_alert=True)
                return

            tx_id = f"rod_{rod}_{int(datetime.datetime.now().timestamp())}"
            text = f"정말 '{rod}' 낚싯대를 구매하시겠습니까?\n가격: {cost:,}골드"
            kb = [
                [
                    InlineKeyboardButton("✅ 예", callback_data=utils.prefix_callback(user["id"], f"buy_rod_confirm_{tx_id}")),
                    InlineKeyboardButton("❌ 아니오", callback_data=utils.prefix_callback(user["id"], f"buy_rod_cancel_{tx_id}"))
                ]
            ]

            if "rod_pending" not in user:
                user["rod_pending"] = {}
            user["rod_pending"][tx_id] = rod
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
            return

        if command.startswith("buy_rod_confirm_") or command.startswith("buy_rod_cancel_"):
            user = database.get_user(query.from_user.id)
            uid = user["id"]

            if command.startswith("buy_rod_confirm_"):
                tx_id = command.replace("buy_rod_confirm_", "")
            else:
                tx_id = command.replace("buy_rod_cancel_", "")

            rod_pending = user.get("rod_pending", {})
            if tx_id not in rod_pending:
                await query.answer("요청이 만료되었거나 잘못되었습니다.", show_alert=True)
                return

            rod = rod_pending.pop(tx_id)

            if command.startswith("buy_rod_cancel_"):
                await query.edit_message_text("❌ 낚싯대 구매가 취소되었습니다.")
                return

            rod_info = config.fishing_rods.get(rod, {})
            cost = rod_info.get("가격", 0)
            if user.get("coin", 0) < cost:
                await query.edit_message_text("❗ 코인이 부족합니다! 구매 실패.")
                return

            user["coin"] = user.get("coin", 0) - cost

            if "equipment" not in user:
                user["equipment"] = {"rod": "나무 낚싯대", "bait": None}
            user["equipment"]["rod"] = rod

            if "rods_owned" not in user:
                user["rods_owned"] = []
            if rod not in user["rods_owned"]:
                user["rods_owned"].append(rod)

            database.save_user(uid)
            await query.edit_message_text(f"🎣 '{rod}' 낚싯대 구매 및 장착 완료!\n잔액: {user['coin']:,} 골드")
            return

        if command.startswith("buy_bait_"):
            user = database.get_user(query.from_user.id)
            bait_key = command.replace("buy_bait_", "")

            key_to_bait = {
                "b1": "평범한 지렁이",
                "b2": "붉은 혈지렁이",
                "b3": "고대 은지렁이",
                "b4": "마법사 지렁이",
                "b5": "차원의 꿈지렁이"
            }
            bait_name = key_to_bait.get(bait_key, bait_key.replace("_", " "))

            if bait_name not in config.baits:
                await query.answer("❗ 존재하지 않는 미끼입니다.", show_alert=True)
                return

            bait_info = config.baits[bait_name]
            if not isinstance(bait_info, dict):
                await query.answer("❗ 미끼 정보가 올바르지 않습니다.", show_alert=True)
                return

            cost = bait_info.get("price", 0)
            if user.get("coin", 0) < cost:
                await query.answer("❗ 코인이 부족합니다!", show_alert=True)
                return

            if bait_name in user.get("baits_owned", []):
                await query.answer("❗ 이미 보유중인 미끼입니다!", show_alert=True)
                return

            user["coin"] = user.get("coin", 0) - cost
            if "baits_owned" not in user:
                user["baits_owned"] = []
            if bait_name not in user["baits_owned"]:
                user["baits_owned"].append(bait_name)
            database.save_user(user["id"])
            await query.edit_message_text(f"🪱 '{bait_name}' 미끼 구매 완료!\n잔액: {user['coin']:,} 골드\n\n/장비에서 장착할 수 있습니다.", parse_mode="HTML")
            return

        # =============================================================================
        # 낚시 실행
        # =============================================================================

        if command == "fishing_go":
            user = database.get_user(query.from_user.id)
            result = game.do_fishing(user, update.effective_chat.id)
            if result.startswith("COOLDOWN:"):
                sec = result.split(":")[1]
                await query.answer(f"⏳ 쿨타임 {sec}초 남았습니다.", show_alert=True)
            else:
                database.save_user(user["id"])
                await query.edit_message_text(result, parse_mode="HTML")
            return

        # =============================================================================
        # 판매 관련 콜백들
        # =============================================================================

        if command == "sell_all":
            user = database.get_user(query.from_user.id)
            inventory = user.get("inventory", [])
            if not inventory:
                await query.answer("❗ 인벤토리가 비어있습니다.", show_alert=True)
                return
            total = sum(f.get("price", 0) for f in inventory if isinstance(f, dict))
            count = len(inventory)
            user["coin"] = user.get("coin", 0) + total
            user["total_gold_earned"] = user.get("total_gold_earned", 0) + total
            user["inventory"] = []
            database.save_user(user["id"])
            await query.edit_message_text(f"💰 총 {count}마리 판매 → {total:,} 골드 획득!")
            return

        if command == "sell_select":
            user = database.get_user(query.from_user.id)
            inventory = user.get("inventory", [])
            if not inventory:
                await query.answer("❗ 인벤토리가 비어있습니다.", show_alert=True)
                return
            uid = user["id"]
            kb = []
            for i, fish in enumerate(inventory[:20], start=1):
                if isinstance(fish, dict):
                    name = fish.get("name", "알 수 없는 물고기")
                    rarity = fish.get("rarity", "일반")
                    price = fish.get("price", 0)
                    label = f"{i}) {name} ({rarity}) - {price:,}골드"
                    kb.append([InlineKeyboardButton(label, callback_data=utils.prefix_callback(uid, f"sell_one_{i}"))])

            if len(inventory) > 20:
                kb.append([InlineKeyboardButton("더 많은 물고기는 /판매 [등급]을 사용하세요", callback_data=utils.prefix_callback(uid, "sell_info"))])

            kb.append([InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(uid, "cmd_sell"))])
            await query.edit_message_text("🐟 판매할 물고기를 선택하세요:", reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
            return

        if command.startswith("sell_one_"):
            user = database.get_user(query.from_user.id)
            try:
                idx = int(command.split("_")[-1]) - 1
                inventory = user.get("inventory", [])
                if idx < 0 or idx >= len(inventory):
                    await query.answer("❗ 잘못된 번호입니다.", show_alert=True)
                    return
                fish = inventory.pop(idx)
                if isinstance(fish, dict):
                    price = fish.get("price", 0)
                    user["coin"] = user.get("coin", 0) + price
                    user["total_gold_earned"] = user.get("total_gold_earned", 0) + price
                    database.save_user(user["id"])
                    await query.edit_message_text(f"💰 {fish.get('name', '물고기')} ({fish.get('rarity', '일반')}) → {price:,} 골드 획득!")
                else:
                    await query.answer("❗ 물고기 데이터가 올바르지 않습니다.", show_alert=True)
            except (ValueError, IndexError):
                await query.edit_message_text("❗ 개별 판매 처리 중 오류가 발생했습니다!")
            return

        if command == "sell_by_rarity":
            user = database.get_user(query.from_user.id)
            uid = user["id"]
            keyboard = [
                [InlineKeyboardButton("일반", callback_data=utils.prefix_callback(uid, "sell_rarity_일반"))],
                [InlineKeyboardButton("희귀", callback_data=utils.prefix_callback(uid, "sell_rarity_희귀"))],
                [InlineKeyboardButton("전설", callback_data=utils.prefix_callback(uid, "sell_rarity_전설"))],
                [InlineKeyboardButton("신화", callback_data=utils.prefix_callback(uid, "sell_rarity_신화"))],
                [InlineKeyboardButton("초월", callback_data=utils.prefix_callback(uid, "sell_rarity_초월"))],
                [InlineKeyboardButton("초신성", callback_data=utils.prefix_callback(uid, "sell_rarity_초신성"))],
                [InlineKeyboardButton("보스", callback_data=utils.prefix_callback(uid, "sell_rarity_보스"))],
                [InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(uid, "cmd_sell"))]
            ]
            text = "💰 판매할 등급을 선택하세요."
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="HTML")
            return

        if command.startswith("sell_rarity_"):
            rarity = command.replace("sell_rarity_", "")
            user = database.get_user(query.from_user.id)
            inventory = user.get("inventory", [])
            fishes = [f for f in inventory if isinstance(f, dict) and f.get("rarity") == rarity]

            if not fishes:
                await query.answer(f"❗ 판매할 {rarity} 물고기가 없습니다.", show_alert=True)
                return

            total = sum(f.get("price", 0) for f in fishes)
            count = len(fishes)
            user["coin"] = user.get("coin", 0) + total
            user["total_gold_earned"] = user.get("total_gold_earned", 0) + total
            user["inventory"] = [f for f in inventory if not (isinstance(f, dict) and f.get("rarity") == rarity)]
            database.save_user(user["id"])
            await query.edit_message_text(f"💰 {rarity} 등급 {count}마리 판매 → {total:,} 골드 획득!")
            return

        if command == "cmd_sell":
            user = database.get_user(query.from_user.id)
            uid = user["id"]
            inventory = user.get("inventory", [])
            if not inventory:
                await query.edit_message_text("❗ 인벤토리가 비어 있습니다.")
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
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
            return

        # =============================================================================
        # 랭킹
        # =============================================================================

        if command in ["rank_level", "rank_fish", "rank_coin"]:
            if not state.users:
                await query.answer("❗ 사용자 정보가 없습니다!", show_alert=True)
                return

            if command == "rank_level":
                sorted_list = sorted(state.users.items(), key=lambda x: x[1].get("level", 1), reverse=True)
                rank_name = "레벨"
                rank_val = lambda d: f"{d.get('level', 1):,}"
            elif command == "rank_fish":
                sorted_list = sorted(state.users.items(), key=lambda x: x[1].get("fishing_count", 0), reverse=True)
                rank_name = "물고기 수"
                rank_val = lambda d: f"{d.get('fishing_count', 0):,}"
            else:
                sorted_list = sorted(state.users.items(), key=lambda x: x[1].get("coin", 0), reverse=True)
                rank_name = "코인"
                rank_val = lambda d: f"{d.get('coin', 0):,}"

            msg = f"🏆 <b>{rank_name} 랭킹</b>\n━━━━━━━━━━━━━━━━━\n"
            for i, (uid_, d) in enumerate(sorted_list[:10], start=1):
                tag = d.get("tag", "Unknown")
                msg += f"{i}. {tag} - {rank_val(d)}\n"
            await query.edit_message_text(msg, parse_mode="HTML")
            return

        # =============================================================================
        # 도감 (보스 포함)
        # =============================================================================

        if command.startswith("dic_"):
            rarity = command.replace("dic_", "")
            user = database.get_user(query.from_user.id)

            if rarity not in config.fish_names_by_rarity:
                await query.answer("❗ 잘못된 등급입니다.", show_alert=True)
                return

            all_fish = config.fish_names_by_rarity[rarity]
            collection = user.get("collection", set())
            if not isinstance(collection, set):
                collection = set(collection) if isinstance(collection, list) else set()

            caught_fish = [f for f in all_fish if f in collection]

            text = f"📖 <b>{rarity} 등급 도감</b>\n━━━━━━━━━━━━━━━━━\n"
            text += f"진행도: {len(caught_fish)}/{len(all_fish)} ({len(caught_fish)/len(all_fish)*100:.1f}%)\n\n"

            if rarity == "보스":
                text += "<b>보스 격퇴 기록:</b>\n"
                boss_records = user.get("boss_fish_caught", {})
                if caught_fish:
                    for boss_name in sorted(caught_fish):
                        count = boss_records.get(boss_name, 0)
                        text += f"👑 {boss_name}: {count}회 격퇴\n"
                else:
                    text += "아직 격퇴한 보스가 없습니다."
            else:
                if caught_fish:
                    text += "<b>수집 완료:</b>\n" + ", ".join(sorted(caught_fish))
                else:
                    text += "아직 잡은 물고기가 없습니다."

            await query.edit_message_text(text, parse_mode="HTML")
            return

        if command == "dummy":
            await query.answer()
            return

        # =============================================================================
        # 장비 관련 콜백들
        # =============================================================================

        if command == "change_rod":
            user = database.get_user(query.from_user.id)
            uid = user["id"]
            rods = user.get("rods_owned", [])
            if not rods:
                await query.answer("보유한 낚싯대가 없습니다.", show_alert=True)
                return

            equipment = user.get("equipment", {"rod": "나무 낚싯대", "bait": None})
            current_rod = equipment.get("rod", "나무 낚싯대")
            text = f"<b>🎣 낚싯대 변경</b>\n현재: {current_rod}\n━━━━━━━━━━━━━━━━━\n"

            kb = []
            for r in set(rods):
                status = " (현재 장착)" if r == current_rod else ""
                kb.append([InlineKeyboardButton(f"🎣 {r}{status}", callback_data=utils.prefix_callback(uid, f"equip_rod_{r}"))])
            kb.append([InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(uid, "equipment_back"))])
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
            return

        if command.startswith("equip_rod_"):
            new_rod = command.replace("equip_rod_", "")
            user = database.get_user(query.from_user.id)
            rods_owned = user.get("rods_owned", [])
            if new_rod not in rods_owned:
                await query.answer("보유하지 않은 낚싯대입니다.", show_alert=True)
                return

            if "equipment" not in user:
                user["equipment"] = {"rod": "나무 낚싯대", "bait": None}
            user["equipment"]["rod"] = new_rod
            database.save_user(user["id"])
            await query.edit_message_text(f"🎣 '{new_rod}' 낚싯대로 변경되었습니다.")
            return

        if command == "change_bait":
            user = database.get_user(query.from_user.id)
            uid = user["id"]
            baits_owned = user.get("baits_owned", [])
            if not baits_owned:
                await query.answer("보유한 지렁이가 없습니다.", show_alert=True)
                return

            equipment = user.get("equipment", {"rod": "나무 낚싯대", "bait": None})
            current_bait = equipment.get("bait", None)
            text = f"<b>🪱 지렁이(미끼) 변경</b>\n현재: {current_bait or '없음'}\n━━━━━━━━━━━━━━━━━\n"

            kb = []
            kb.append([InlineKeyboardButton("❌ 미끼 해제", callback_data=utils.prefix_callback(uid, "equip_bait_none"))])
            for b in baits_owned:
                status = " (현재 장착)" if b == current_bait else ""
                kb.append([InlineKeyboardButton(f"🪱 {b}{status}", callback_data=utils.prefix_callback(uid, f"equip_bait_{b}"))])
            kb.append([InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(uid, "equipment_back"))])
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
            return

        if command.startswith("equip_bait_"):
            bait_name = command.replace("equip_bait_", "")
            user = database.get_user(query.from_user.id)

            if bait_name == "none":
                if "equipment" not in user:
                    user["equipment"] = {"rod": "나무 낚싯대", "bait": None}
                user["equipment"]["bait"] = None
                database.save_user(user["id"])
                await query.edit_message_text("🪱 미끼를 해제했습니다.")
                return

            baits_owned = user.get("baits_owned", [])
            if bait_name not in baits_owned:
                await query.answer("보유하지 않은 지렁이입니다.", show_alert=True)
                return

            if "equipment" not in user:
                user["equipment"] = {"rod": "나무 낚싯대", "bait": None}
            user["equipment"]["bait"] = bait_name
            database.save_user(user["id"])
            await query.edit_message_text(f"🪱 '{bait_name}' 지렁이를 장착했습니다.")
            return

        if command == "equipment_back":
            user = database.get_user(query.from_user.id)
            uid = user["id"]
            equipment = user.get("equipment", {"rod": "나무 낚싯대", "bait": None})
            current_rod = equipment.get("rod", "나무 낚싯대")
            current_bait = equipment.get("bait", None)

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
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
            return

        # =============================================================================
        # 펫 장비 관리 콜백들
        # =============================================================================

        if command == "pet_equipment_manage":
            user = database.get_user(query.from_user.id)
            pet_equipped = user.get("pet_equipped")
            if not pet_equipped or not isinstance(pet_equipped, dict):
                await query.answer("❗ 펫이 장착되어 있지 않습니다.", show_alert=True)
                return
            text, markup = build_pet_equipment_menu(user)
            await query.edit_message_text(text, reply_markup=markup, parse_mode="HTML")
            return

        if command in ["equip_weapon", "equip_armor", "equip_accessory"]:
            user = database.get_user(query.from_user.id)
            pet_equipped = user.get("pet_equipped")
            if not pet_equipped or not isinstance(pet_equipped, dict):
                await query.answer("❗ 펫이 장착되어 있지 않습니다.", show_alert=True)
                return
            equipment_type = command.replace("equip_", "")
            text, markup = build_equipment_selection_menu(user, equipment_type)
            await query.edit_message_text(text, reply_markup=markup, parse_mode="HTML")
            return

        if command.startswith("unequip_"):
            user = database.get_user(query.from_user.id)
            equipment_type = command.replace("unequip_", "")

            pet_equipped = user.get("pet_equipped")
            if not pet_equipped or not isinstance(pet_equipped, dict):
                await query.answer("❗ 펫이 장착되어 있지 않습니다.", show_alert=True)
                return

            if "pet_equipment" not in user:
                user["pet_equipment"] = {"weapon": None, "armor": None, "accessory": None}

            current_equipment = user["pet_equipment"].get(equipment_type)

            user["pet_equipment"][equipment_type] = None
            database.save_user(user["id"])

            type_names = {"weapon": "무기", "armor": "방어구", "accessory": "액세서리"}
            type_name = type_names.get(equipment_type, equipment_type)

            if current_equipment:
                await query.edit_message_text(
                    f"✅ {current_equipment.get('name', type_name)}을(를) 해제했습니다.\n"
                    f"인벤토리에는 그대로 보관됩니다."
                )
            else:
                await query.edit_message_text(f"❗ 장착된 {type_name}가 없습니다.")
            return

        if command.startswith("do_equip_"):
            user = database.get_user(query.from_user.id)
            parts = command.split("_")
            if len(parts) < 4:
                await query.answer("❗ 잘못된 장비 명령입니다.", show_alert=True)
                return

            equipment_type = parts[2]
            try:
                equipment_index = int(parts[3])
            except (ValueError, IndexError):
                await query.answer("❗ 잘못된 장비 번호입니다.", show_alert=True)
                return

            pet_equipped = user.get("pet_equipped")
            if not pet_equipped or not isinstance(pet_equipped, dict):
                await query.answer("❗ 펫이 장착되어 있지 않습니다.", show_alert=True)
                return

            equipment_inventory = user.get("pet_equipment_inventory", {})
            equipment_list = equipment_inventory.get(equipment_type, [])

            if equipment_index < 0 or equipment_index >= len(equipment_list):
                await query.answer("❗ 잘못된 장비 번호입니다.", show_alert=True)
                return

            selected_equipment = equipment_list[equipment_index]

            if "pet_equipment" not in user:
                user["pet_equipment"] = {"weapon": None, "armor": None, "accessory": None}

            user["pet_equipment"][equipment_type] = selected_equipment
            database.save_user(user["id"])

            await query.edit_message_text(
                f"✅ {selected_equipment['name']} ({selected_equipment['rarity']}) 장착 완료!\n"
                f"🐾 장착 펫: [{pet_equipped.get('rarity', '일반')}] {pet_equipped.get('name', '이름없음')}"
            )
            return

        # =============================================================================
        # 펫 장비 구매 콜백들
        # =============================================================================

        if command.startswith("buy_equipment_"):
            user = database.get_user(query.from_user.id)
            parts = command.split("_")
            if len(parts) < 4:
                await query.answer("❗ 잘못된 장비 구매 명령입니다.", show_alert=True)
                return

            equipment_type = parts[2]
            rarity = parts[3]

            type_names = {"weapon": "무기", "armor": "방어구", "accessory": "액세서리"}
            type_name = type_names.get(equipment_type, equipment_type)

            if type_name not in config.pet_equipment_data or rarity not in config.pet_equipment_data[type_name]:
                await query.answer("❗ 존재하지 않는 장비입니다.", show_alert=True)
                return

            equipment_info = config.pet_equipment_data[type_name][rarity]
            if not isinstance(equipment_info, dict):
                await query.answer("❗ 장비 정보가 올바르지 않습니다.", show_alert=True)
                return

            cost = equipment_info.get("price", 0)

            if user.get("coin", 0) < cost:
                await query.answer("❗ 코인이 부족합니다!", show_alert=True)
                return

            pet_equipped = user.get("pet_equipped")
            if not pet_equipped or not isinstance(pet_equipped, dict):
                await query.answer("❗ 펫을 먼저 장착해주세요!", show_alert=True)
                return

            user["coin"] = user.get("coin", 0) - cost

            if "pet_equipment_inventory" not in user:
                user["pet_equipment_inventory"] = {"weapon": [], "armor": [], "accessory": []}

            equipment_item = {
                "name": equipment_info.get("name", "알 수 없는 장비"),
                "rarity": rarity,
                "type": equipment_type,
                "stats": {
                    "attack_bonus": equipment_info.get("attack_bonus", 0),
                    "hp_bonus": equipment_info.get("hp_bonus", 0),
                    "agility_bonus": equipment_info.get("agility_bonus", 0)
                }
            }

            user["pet_equipment_inventory"][equipment_type].append(equipment_item)

            if "pet_equipment" not in user:
                user["pet_equipment"] = {"weapon": None, "armor": None, "accessory": None}
            user["pet_equipment"][equipment_type] = equipment_item

            database.save_user(user["id"])

            await query.edit_message_text(
                f"✅ {equipment_info.get('name', '장비')} 구매 및 장착 완료!\n"
                f"💰 비용: {cost:,}골드\n"
                f"🐾 현재 장착된 펫: [{pet_equipped.get('rarity', '일반')}] {pet_equipped.get('name', '이름없음')}\n"
                f"📦 인벤토리에 추가되었습니다."
            )
            return

        # =============================================================================
        # 펫 관련 콜백들
        # =============================================================================

        if command == "pet_equip":
            user = database.get_user(query.from_user.id)
            pets_owned = user.get("pets_owned", [])
            if not pets_owned:
                await query.answer("보유한 펫이 없습니다.", show_alert=True)
                return
            page = 1
            text_msg, markup = build_pet_equip_page(user, page)
            await query.edit_message_text(text_msg, reply_markup=markup, parse_mode="HTML")
            return

        if command.startswith("pet_equip_page_"):
            user = database.get_user(query.from_user.id)
            try:
                page = int(command.split("_")[-1])
            except (ValueError, IndexError):
                await query.answer("페이지 정보 오류", show_alert=True)
                return
            text_msg, markup = build_pet_equip_page(user, page)
            await query.edit_message_text(text_msg, reply_markup=markup, parse_mode="HTML")
            return

        if command.startswith("do_pet_equip_"):
            user = database.get_user(query.from_user.id)
            try:
                idx = int(command.replace("do_pet_equip_", "")) - 1
                success, message = game.equip_pet(user, idx)
                if success:
                    database.save_user(user["id"])
                await query.edit_message_text(message)
            except (ValueError, IndexError):
                await query.edit_message_text("펫 장착 처리 중 오류가 발생했습니다!")
            return

        if command == "pet_level":
            user = database.get_user(query.from_user.id)
            pet_equipped = user.get("pet_equipped")
            if not pet_equipped or not isinstance(pet_equipped, dict):
                await query.answer("펫이 장착되어 있지 않습니다.", show_alert=True)
                return
            text_msg, markup = build_pet_level_info(pet_equipped)
            await query.edit_message_text(text_msg, reply_markup=markup, parse_mode="HTML")
            return

        if command.startswith("pet_stat_"):
            user = database.get_user(query.from_user.id)
            pet_equipped = user.get("pet_equipped")
            if not pet_equipped or not isinstance(pet_equipped, dict):
                await query.answer("펫이 장착되어 있지 않습니다.", show_alert=True)
                return

            stat_type = command.split("_")[-1]
            success, message = game.upgrade_pet_stat(user, stat_type)
            if success:
                database.save_user(user["id"])
                text_msg, markup = build_pet_level_info(pet_equipped)
                await query.edit_message_text(text_msg, reply_markup=markup, parse_mode="HTML")
            else:
                await query.answer(message, show_alert=True)
            return

        if command == "pet_feed":
            user = database.get_user(query.from_user.id)
            pet_equipped = user.get("pet_equipped")
            if not pet_equipped or not isinstance(pet_equipped, dict):
                await query.answer("펫이 장착되어 있지 않습니다.", show_alert=True)
                return

            if pet_equipped.get("level", 1) >= 200:
                await query.answer("이 펫은 이미 만렙(200)입니다.", show_alert=True)
                return

            next_level_xp = config.level_requirements.get(pet_equipped.get("level", 1) + 1, 0)
            current_xp = pet_equipped.get("xp", 0)
            need_xp = next_level_xp - current_xp if pet_equipped.get("level", 1) < 200 else 0

            text = (
                f"<b>🍖 펫 먹이</b>\n"
                f"이름: {pet_equipped.get('name', '이름없음')} (Lv.{pet_equipped.get('level', 1)})\n"
                f"현재경험치: {current_xp:,}\n"
                f"다음 레벨까지: {need_xp:,}\n"
                "━━━━━━━━━━━━━━━━━\n"
                "먹이로 사용할 물고기 등급을 선택하세요."
            )
            markup = build_pet_feed_menu()
            await query.edit_message_text(text, reply_markup=markup, parse_mode="HTML")
            return

        if command == "pet_feed_all":
            user = database.get_user(query.from_user.id)
            pet_equipped = user.get("pet_equipped")
            if not pet_equipped or not isinstance(pet_equipped, dict):
                await query.answer("펫이 장착되어 있지 않습니다.", show_alert=True)
                return

            if pet_equipped.get("level", 1) >= 200:
                await query.answer("이 펫은 이미 만렙(200)입니다.", show_alert=True)
                return

            success, message = game.feed_pet_with_all_fish(user)
            if success:
                database.save_user(user["id"])
            await query.edit_message_text(message, parse_mode="HTML")
            return

        if command.startswith("pet_feed_rarity_"):
            user = database.get_user(query.from_user.id)
            pet_equipped = user.get("pet_equipped")
            if not pet_equipped or not isinstance(pet_equipped, dict):
                await query.answer("펫이 장착되어 있지 않습니다.", show_alert=True)
                return

            if pet_equipped.get("level", 1) >= 200:
                await query.answer("이 펫은 이미 만렙(200)입니다.", show_alert=True)
                return

            rar = command.split("_")[-1]
            success, message = game.feed_pet_with_fish(user, rar)
            if success:
                database.save_user(user["id"])
            await query.edit_message_text(message, parse_mode="HTML")
            return

        if command == "pet_pvp_info":
            user = database.get_user(query.from_user.id)
            pet = user.get("pet_equipped")
            if not pet or not isinstance(pet, dict):
                await query.answer("❗ 펫이 장착되어 있지 않습니다.", show_alert=True)
                return
            msg = game.get_pet_combat_info(user, pet)
            try:
                await query.edit_message_text(msg, parse_mode="HTML")
            except Exception:
                await query.message.reply_text(msg, parse_mode="HTML")
            return

        if command == "pet_back":
            user = database.get_user(query.from_user.id)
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
            try:
                await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
            except Exception:
                await query.message.reply_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
            return

        # =============================================================================
        # 장비 판매 (낚싯대 / 미끼 - 통합 번호 목록)
        # =============================================================================

        if command == "sell_equipment":
            user = database.get_user(query.from_user.id)
            rods = user.get("rods_owned", [])
            baits_owned = user.get("baits_owned", [])

            sellable_rods = [r for r in rods if r != "나무 낚싯대"]

            if not sellable_rods and not baits_owned:
                await query.answer("판매할 수 있는 장비가 없습니다.", show_alert=True)
                return

            text_lines = ["<b>📦 장비 판매</b>\n판매할 장비를 선택하세요.", "━━━━━━━━━━━━━━━━━"]
            buttons = []
            idx = 1

            for rod_name in sellable_rods:
                text_lines.append(f"{idx}. [낚싯대] {rod_name}")
                buttons.append([InlineKeyboardButton(str(idx), callback_data=utils.prefix_callback(user["id"], f"sell_rod_{idx}"))])
                idx += 1

            for bait_name in baits_owned:
                text_lines.append(f"{idx}. [지렁이] {bait_name}")
                buttons.append([InlineKeyboardButton(str(idx), callback_data=utils.prefix_callback(user["id"], f"sell_bait_{idx}"))])
                idx += 1

            buttons.append([InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(user["id"], "equipment_back"))])
            text = "\n".join(text_lines)
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode="HTML")
            return

        if command.startswith("sell_rod_"):
            user = database.get_user(query.from_user.id)
            rods_owned = user.get("rods_owned", [])
            sellable_rods = [r for r in rods_owned if r != "나무 낚싯대"]
            try:
                idx = int(command.replace("sell_rod_", "")) - 1
                if idx < 0 or idx >= len(sellable_rods):
                    await query.answer("잘못된 번호입니다.", show_alert=True)
                    return
                rod_name = sellable_rods[idx]

                if rod_name not in config.fishing_rods:
                    await query.answer("❗ 알 수 없는 장비입니다.", show_alert=True)
                    return

                rod_info = config.fishing_rods[rod_name]
                if not isinstance(rod_info, dict):
                    await query.answer("❗ 장비 정보가 올바르지 않습니다.", show_alert=True)
                    return

                base_price = rod_info.get("가격", 0)
                sell_price = int(base_price * (0.9 if random.random() < 0.5 else 0.5))

                user["coin"] = user.get("coin", 0) + sell_price
                user["rods_owned"].remove(rod_name)

                equipment = user.get("equipment", {"rod": "나무 낚싯대", "bait": None})
                if equipment.get("rod") == rod_name:
                    equipment["rod"] = "나무 낚싯대"

                database.save_user(user["id"])

                condition = "새상품" if sell_price == int(base_price * 0.9) else "중고품"
                msg = f"💰 '{rod_name}' 판매 완료!\n상태: {condition}\n판매가: {sell_price:,}골드\n잔액: {user['coin']:,}골드"
                await query.edit_message_text(msg, parse_mode="HTML")
            except (ValueError, IndexError):
                await query.edit_message_text("장비 판매 처리 중 오류가 발생했습니다!", parse_mode="HTML")
            return

        if command.startswith("sell_bait_"):
            user = database.get_user(query.from_user.id)
            rods_owned = user.get("rods_owned", [])
            sellable_rods = [r for r in rods_owned if r != "나무 낚싯대"]
            baits_owned = user.get("baits_owned", [])
            rod_count = len(sellable_rods)

            try:
                idx_total = int(command.replace("sell_bait_", "")) - 1
                idx_bait = idx_total - rod_count

                if idx_bait < 0 or idx_bait >= len(baits_owned):
                    await query.answer("잘못된 번호입니다.", show_alert=True)
                    return

                bait_name = baits_owned[idx_bait]
                if bait_name not in config.baits:
                    await query.answer("❗ 알 수 없는 지렁이(미끼)입니다.", show_alert=True)
                    return

                bait_info = config.baits[bait_name]
                if not isinstance(bait_info, dict):
                    await query.answer("❗ 미끼 정보가 올바르지 않습니다.", show_alert=True)
                    return

                base_price = bait_info.get("price", 0)
                sell_price = int(base_price * (0.9 if random.random() < 0.5 else 0.5))

                user["coin"] = user.get("coin", 0) + sell_price
                baits_owned.remove(bait_name)

                equipment = user.get("equipment", {"rod": "나무 낚싯대", "bait": None})
                if equipment.get("bait") == bait_name:
                    equipment["bait"] = None

                database.save_user(user["id"])

                condition = "새상품" if sell_price == int(base_price * 0.9) else "중고품"
                msg = f"💰 '{bait_name}' 판매 완료!\n상태: {condition}\n판매가: {sell_price:,}골드\n잔액: {user['coin']:,}골드"
                await query.edit_message_text(msg, parse_mode="HTML")
            except (ValueError, IndexError):
                await query.edit_message_text("장비 판매 처리 중 오류가 발생했습니다!", parse_mode="HTML")
            return

        # =============================================================================
        # 암호화폐 콜백 (실제 표시 로직은 fishing_crypto.py)
        # =============================================================================

        if command.startswith("crypto_detail_"):
            await crypto.handle_crypto_detail(query, context, command)
            return
        if command == "crypto_portfolio":
            await crypto.handle_crypto_portfolio(query, context)
            return
        if command == "crypto_back":
            await crypto.handle_crypto_back(query, context)
            return

        # =============================================================================
        # 여기까지 처리되지 않은 콜백은 경매장 핸들러로 위임
        # =============================================================================

        handled = await auction.handle_auction_callback(update, context, command)
        if not handled:
            try:
                await query.answer()
            except Exception:
                pass

    except Exception as e:
        print(f"버튼 핸들러 오류: {e}")
        try:
            await query.answer("❗ 처리 중 오류가 발생했습니다.", show_alert=True)
        except Exception:
            pass
