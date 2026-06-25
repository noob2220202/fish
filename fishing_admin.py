# -*- coding: utf-8 -*-
"""
NAGSI Fishing Bot - 관리자 전용 명령어 (경고/벤/지급/회수/초기화/공지 등).

버그 수정 메모:
1. 원본 fishing9.py에서 `unban_user_command`(/벤해제) 정의가 끝난 직후
   같은 들여쓰기 레벨로 "펫 삭제" 코드 블록이 `async def` 헤더 없이 바로
   이어져 있었다. Python 문법상 들여쓰기가 같으면 같은 함수 본문으로
   취급되므로, 실제로는 /벤해제를 칠 때마다 unban_user_command 가 끝난 뒤
   대상 사용자의 펫 목록을 보여주며 pending_pet_remove 상태에 진입하는
   부작용이 있었다. 그 헤더 없는 블록을 `pet_delete_command`로 복구해서
   분리했다.
2. register_extended_admin_commands()에서 "/펫삭제"가 위에서 복구한
   pet_delete_command가 아니라 (이름으로 펫을 지우는) pet_remove_command에
   연결되어 있었다 (인자 없이 호출되므로 /펫삭제는 항상 사용법 안내만
   출력하고 실제로는 동작하지 않았음). pet_delete_command로 고쳤다.
3. register_extended_admin_commands() 자체가 main()에서 한 번도
   호출되지 않아 /펫삭제, /장비삭제, /인벤토리초기화, /사용자초기화, /밴
   다섯 명령어가 전부 죽어있었다. fishing9.py 진입점에서 이 함수를
   호출하도록 연결할 것 (해당 부분은 fishing9.py 쪽에서 처리).
4. ban_user_command의 `if 'banned_users' not in globals(): ...` 체크는
   원본에서도 banned_users가 이미 모듈 전역으로 항상 존재해서 한 번도
   참이 될 수 없는 죽은 분기였다. state.banned_users를 직접 사용하도록
   정리했다.
5. admin_followup()이 두 번 정의되어 있었는데(파트4, 파트8) 내용이
   동일해서 하나만 남겼다.
6. ad_list_command()가 두 번 정의되어 있었는데, 마크다운 특수문자
   파싱 오류를 막기 위해 parse_mode 없이 다시 쓴 두 번째 버전이 실제로
   쓰이고 있었으므로 그것만 남겼다.
"""

import datetime

from telegram import Update
from telegram.ext import ContextTypes, MessageHandler, filters

import fishing_ads as ads
import fishing_auth as auth
import fishing_config as config
import fishing_database as database
import fishing_game as game
import fishing_state as state


@auth.admin_only
async def warn_user_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """경고 주기 명령어 /경고"""
    replied = update.message.reply_to_message
    if not replied:
        await update.message.reply_text("⚠️ 대상 사용자의 메시지에 답장으로 사용하세요.")
        return

    target_id = replied.from_user.id
    target_user = database.get_user(target_id, replied.from_user.username)

    warning_count, is_banned = auth.add_warning(target_id)

    if is_banned:
        await update.message.reply_text(
            f"⚠️ {target_user.get('tag', 'Unknown')}님이 경고 {warning_count}회로 벤되었습니다."
        )
    else:
        await update.message.reply_text(
            f"⚠️ {target_user.get('tag', 'Unknown')}님에게 경고를 주었습니다. (현재 {warning_count}/3)"
        )


@auth.admin_only
async def unwarn_user_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """경고 차감 명령어 /경고차감"""
    replied = update.message.reply_to_message
    if not replied:
        await update.message.reply_text("⚠️ 대상 사용자의 메시지에 답장으로 사용하세요.")
        return

    target_id = replied.from_user.id
    target_user = database.get_user(target_id, replied.from_user.username)

    remaining = auth.remove_warning(target_id)
    await update.message.reply_text(
        f"✅ {target_user.get('tag', 'Unknown')}님의 경고를 차감했습니다. (현재 {remaining}/3)"
    )


@auth.admin_only
async def unban_user_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """벤 해제 명령어 /벤해제"""
    replied = update.message.reply_to_message
    if not replied:
        await update.message.reply_text("⚠️ 대상 사용자의 메시지에 답장으로 사용하세요.")
        return

    target_id = replied.from_user.id
    target_user = database.get_user(target_id, replied.from_user.username)

    auth.unban_user(target_id)
    await update.message.reply_text(
        f"✅ {target_user.get('tag', 'Unknown')}님의 벤을 해제했습니다."
    )


@auth.admin_only
async def pet_delete_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """펫 삭제 명령어 /펫삭제 (번호 또는 'all' 입력 대기)"""
    replied = update.message.reply_to_message
    if not replied:
        await update.message.reply_text("⚠️ 대상 사용자의 메시지에 답장으로 사용하세요.")
        return

    target_id = replied.from_user.id
    admin_id = update.effective_user.id

    user = database.get_user(target_id, replied.from_user.username)
    pets = user.get("pets_owned", [])

    if not pets:
        await update.message.reply_text("❗ 해당 사용자는 펫을 보유하고 있지 않습니다.")
        return

    # 펫 목록 표시
    text = f"🐾 {user.get('tag', 'Unknown')}님의 펫 목록:\n\n"
    for i, pet in enumerate(pets[:20], 1):  # 최대 20개만 표시
        if isinstance(pet, dict):
            name = pet.get('name', '이름없음')
            rarity = pet.get('rarity', '일반')
            level = pet.get('level', 1)
            text += f"{i}. [{rarity}] {name} (Lv.{level})\n"

    text += f"\n삭제할 펫 번호를 입력하세요 (1-{len(pets)})\n또는 'all'로 모든 펫 삭제:"

    state.pending_pet_remove[admin_id] = target_id
    await update.message.reply_text(text)


@auth.admin_only
async def pet_give_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """펫 지급 명령어 /펫지급 (이름) (레벨)"""
    try:
        replied = update.message.reply_to_message
        if not replied:
            await update.effective_message.reply_text("⚠️ 대상 메시지에 답장 형태로 /펫지급 (이름) (레벨) 을 입력하세요.")
            return

        # 명령어 파싱
        args = update.message.text.split()
        if len(args) < 3:
            await update.effective_message.reply_text(
                "⚠️ 사용법: /펫지급 (펫이름) (레벨)\n"
                "예시: /펫지급 아누비스 50"
            )
            return

        pet_name = args[1].strip()
        try:
            pet_level = int(args[2])
            if pet_level < 1 or pet_level > 100:
                raise ValueError()
        except ValueError:
            await update.effective_message.reply_text("⚠️ 펫 레벨은 1~100 사이의 숫자여야 합니다.")
            return

        # 펫 이름으로 등급 찾기
        pet_rarity = None
        for rarity, names in config.pet_names_by_rarity.items():
            if pet_name in names:
                pet_rarity = rarity
                break

        if not pet_rarity:
            # 사용 가능한 펫 목록 표시
            available_pets = []
            for rarity, names in config.pet_names_by_rarity.items():
                available_pets.extend([f"[{rarity}] {name}" for name in names])

            pets_text = "\n".join(available_pets[:30])
            if len(available_pets) > 30:
                pets_text += f"\n... 및 {len(available_pets) - 30}개 더"

            await update.effective_message.reply_text(
                f"❗ '{pet_name}' 펫을 찾을 수 없습니다.\n"
                f"기존에 등록된 펫만 지급 가능합니다.\n\n"
                f"사용 가능한 펫:\n{pets_text}"
            )
            return

        # 대상 사용자에게 펫 지급
        target_id = replied.from_user.id
        target_user = database.get_user(target_id, replied.from_user.username)

        new_pet = game.get_random_pet(pet_rarity)

        # 명령어에서 지정한 펫 이름으로 변경
        new_pet["name"] = pet_name

        # 레벨만 변경하고 스탯은 정상적으로 계산
        new_pet["level"] = pet_level
        new_pet["xp"] = 0
        new_pet["stat_points"] = 0  # 스탯 포인트 초기화

        # 레벨에 따른 스탯 포인트 추가
        if pet_level > 1:
            additional_stat_points = (pet_level - 1) * 3  # 레벨당 3 스탯 포인트
            new_pet["stat_points"] = additional_stat_points

        # 사용자 펫 목록에 추가
        if "pets_owned" not in target_user:
            target_user["pets_owned"] = []
        target_user["pets_owned"].append(new_pet)

        database.save_user(target_id)

        await update.effective_message.reply_text(
            f"✅ {target_user.get('tag', 'Unknown')}님에게 펫을 지급했습니다!\n"
            f"🐾 펫: [{pet_rarity}] {pet_name} (Lv.{pet_level})\n"
            f"❤️ HP: {new_pet['hp']}\n"
            f"⚔️ 공격력: {new_pet['attack']}\n"
            f"⚡ 민첩성: {new_pet['agility']}\n"
            f"📊 스탯 포인트: {new_pet.get('stat_points', 0)}개"
        )

    except Exception as e:
        print(f"펫 지급 명령어 오류: {e}")
        await update.effective_message.reply_text("❗ 펫 지급 중 오류가 발생했습니다.")


def get_base_stats_by_rarity(pet_rarity: str) -> int:
    """등급별 기본 스탯 반환 (확인용)"""
    if pet_rarity == "초신성":
        return 20
    elif pet_rarity == "레전드":
        return 25
    else:
        return {"일반": 5, "희귀": 7, "전설": 9, "신화": 11, "초월": 13}.get(pet_rarity, 5)


@auth.admin_only
async def pet_remove_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """펫 제거 명령어 /펫제거 (이름)"""
    try:
        replied = update.message.reply_to_message
        if not replied:
            await update.effective_message.reply_text("⚠️ 대상 메시지에 답장 형태로 /펫제거 (이름) 을 입력하세요.")
            return

        # 명령어 파싱
        args = update.message.text.split()
        if len(args) < 2:
            await update.effective_message.reply_text(
                "⚠️ 사용법: /펫제거 (펫이름)\n"
                "예시: /펫제거 아누비스"
            )
            return

        pet_name = args[1].strip()

        # 대상 사용자 정보 가져오기
        target_id = replied.from_user.id
        target_user = database.get_user(target_id, replied.from_user.username)

        pets = target_user.get("pets_owned", [])
        if not pets:
            await update.effective_message.reply_text(
                f"❗ {target_user.get('tag', 'Unknown')}님은 펫을 보유하고 있지 않습니다."
            )
            return

        # 해당 이름의 펫 찾기
        removed_pets = []
        remaining_pets = []

        for pet in pets:
            if isinstance(pet, dict) and pet.get("name") == pet_name:
                removed_pets.append(pet)
            else:
                remaining_pets.append(pet)

        if not removed_pets:
            # 보유한 펫 목록 표시
            pet_list = []
            for pet in pets:
                if isinstance(pet, dict):
                    name = pet.get('name', '이름없음')
                    rarity = pet.get('rarity', '일반')
                    level = pet.get('level', 1)
                    pet_list.append(f"[{rarity}] {name} (Lv.{level})")

            pets_text = "\n".join(pet_list[:20])  # 최대 20개만 표시
            if len(pet_list) > 20:
                pets_text += f"\n... 및 {len(pet_list) - 20}마리 더"

            await update.effective_message.reply_text(
                f"❗ {target_user.get('tag', 'Unknown')}님은 '{pet_name}' 펫을 보유하고 있지 않습니다.\n\n"
                f"보유한 펫:\n{pets_text}"
            )
            return

        # 장착된 펫이 제거될 경우 해제
        pet_equipped = target_user.get("pet_equipped")
        if pet_equipped and isinstance(pet_equipped, dict) and pet_equipped.get("name") == pet_name:
            target_user["pet_equipped"] = None

        # 펫 제거
        target_user["pets_owned"] = remaining_pets
        database.save_user(target_id)

        removed_count = len(removed_pets)
        if removed_count == 1:
            removed_pet = removed_pets[0]
            await update.effective_message.reply_text(
                f"✅ {target_user.get('tag', 'Unknown')}님의 펫을 제거했습니다!\n"
                f"🐾 제거된 펫: [{removed_pet.get('rarity', '일반')}] {pet_name} (Lv.{removed_pet.get('level', 1)})"
            )
        else:
            await update.effective_message.reply_text(
                f"✅ {target_user.get('tag', 'Unknown')}님의 '{pet_name}' 펫 {removed_count}마리를 제거했습니다!"
            )

    except Exception as e:
        print(f"펫 제거 명령어 오류: {e}")
        await update.effective_message.reply_text("❗ 펫 제거 중 오류가 발생했습니다.")


@auth.admin_only
async def equipment_remove_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """장비 삭제 명령어 /장비삭제"""
    replied = update.message.reply_to_message
    if not replied:
        await update.message.reply_text("⚠️ 대상 사용자의 메시지에 답장으로 사용하세요.")
        return

    target_id = replied.from_user.id
    admin_id = update.effective_user.id

    user = database.get_user(target_id, replied.from_user.username)

    # 장비 정보 표시
    equipment = user.get("equipment", {})
    rods_owned = user.get("rods_owned", [])
    baits_owned = user.get("baits_owned", [])

    text = f"⚔️ {user.get('tag', 'Unknown')}님의 장비 현황:\n\n"
    text += f"🎣 현재 낚싯대: {equipment.get('rod', '없음')}\n"
    text += f"🪱 현재 미끼: {equipment.get('bait', '없음')}\n\n"
    text += f"보유 낚싯대 ({len(rods_owned)}개):\n"
    for rod in rods_owned:
        text += f"- {rod}\n"
    text += f"\n보유 미끼 ({len(baits_owned)}개):\n"
    for bait in baits_owned:
        text += f"- {bait}\n"

    text += "\n삭제 옵션을 선택하세요:\n"
    text += "1. rods - 모든 낚싯대 삭제\n"
    text += "2. baits - 모든 미끼 삭제\n"
    text += "3. all - 모든 장비 삭제"

    state.pending_equipment_remove[admin_id] = target_id
    await update.message.reply_text(text)


@auth.admin_only
async def inventory_clear_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """인벤토리 초기화 명령어 /인벤토리초기화"""
    replied = update.message.reply_to_message
    if not replied:
        await update.message.reply_text("⚠️ 대상 사용자의 메시지에 답장으로 사용하세요.")
        return

    target_id = replied.from_user.id
    admin_id = update.effective_user.id

    user = database.get_user(target_id, replied.from_user.username)
    inventory = user.get("inventory", [])

    text = f"📦 {user.get('tag', 'Unknown')}님의 인벤토리:\n"
    text += f"보유 물고기: {len(inventory)}마리\n\n"
    text += "⚠️ 정말로 모든 인벤토리를 삭제하시겠습니까?\n"
    text += "'yes'를 입력하여 확인하세요:"

    state.pending_inventory_clear[admin_id] = target_id
    await update.message.reply_text(text)


@auth.admin_only
async def user_reset_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """사용자 데이터 완전 초기화 /사용자초기화"""
    replied = update.message.reply_to_message
    if not replied:
        await update.message.reply_text("⚠️ 대상 사용자의 메시지에 답장으로 사용하세요.")
        return

    target_id = replied.from_user.id
    admin_id = update.effective_user.id

    user = database.get_user(target_id, replied.from_user.username)

    text = f"💣 {user.get('tag', 'Unknown')}님 데이터 완전 초기화\n\n"
    text += f"현재 데이터:\n"
    text += f"💰 골드: {user.get('coin', 0):,}\n"
    text += f"📊 레벨: {user.get('level', 1)}\n"
    text += f"🎣 낚시 횟수: {user.get('fishing_count', 0)}\n"
    text += f"🐾 펫: {len(user.get('pets_owned', []))}마리\n"
    text += f"📦 인벤토리: {len(user.get('inventory', []))}개\n\n"
    text += "⚠️ 이 작업은 되돌릴 수 없습니다!\n"
    text += "'RESET'을 정확히 입력하여 확인하세요:"

    state.pending_data_reset[admin_id] = target_id
    await update.message.reply_text(text)


@auth.admin_only
async def ban_user_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """사용자 밴 명령어 /밴"""
    replied = update.message.reply_to_message
    if not replied:
        await update.message.reply_text("⚠️ 대상 사용자의 메시지에 답장으로 사용하세요.")
        return

    target_id = replied.from_user.id
    user = database.get_user(target_id, replied.from_user.username)

    state.banned_users.add(target_id)

    # 사용자 데이터에 밴 마크
    user['banned'] = True
    user['ban_reason'] = '매크로 사용'
    user['ban_date'] = datetime.datetime.now().isoformat()
    database.save_user(target_id)

    await update.message.reply_text(f"🔨 {user.get('tag', 'Unknown')}님이 밴되었습니다.")


async def admin_followup(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """관리자 후속 메시지 처리 (공지/코인지급/코인회수)"""
    try:
        admin_id = update.effective_user.id

        # 공지 처리
        if admin_id in state.pending_announcement:
            announcement_text = update.message.text
            chat_ids = database.get_all_approved_chats()
            success_count = 0
            for chat in chat_ids:
                try:
                    await context.bot.send_message(chat_id=chat, text=f"📢 공지: {announcement_text}")
                    success_count += 1
                except Exception as e:
                    print(f"공지 전송 실패: {chat} - {e}")
            await update.effective_message.reply_text(f"✅ 공지 전송 완료! ({success_count}개 채팅방)")
            del state.pending_announcement[admin_id]
            return True

        # 코인 지급 처리
        if admin_id in state.pending_coingive:
            try:
                amount = int(update.message.text.strip())
                if amount <= 0:
                    raise ValueError()
            except ValueError:
                await update.effective_message.reply_text("⚠️ 올바른 금액을 입력해주세요.")
                return True

            target_id = state.pending_coingive.pop(admin_id)
            target_user = database.get_user(target_id)
            target_user["coin"] = target_user.get("coin", 0) + amount
            database.save_user(target_id)
            await update.effective_message.reply_text(f"✅ {target_user.get('tag', 'Unknown')}님에게 {amount:,} 코인을 지급했습니다.")
            return True

        # 코인 회수 처리
        if admin_id in state.pending_coinremove:
            try:
                amount = int(update.message.text.strip())
                if amount <= 0:
                    raise ValueError()
            except ValueError:
                await update.effective_message.reply_text("⚠️ 올바른 금액을 입력해주세요.")
                return True

            target_id = state.pending_coinremove.pop(admin_id)
            target_user = database.get_user(target_id)
            target_user["coin"] = max(0, target_user.get("coin", 0) - amount)
            database.save_user(target_id)
            await update.effective_message.reply_text(f"✅ {target_user.get('tag', 'Unknown')}님에게서 {amount:,} 코인을 회수했습니다.")
            return True

        return False  # 처리되지 않음

    except Exception as e:
        print(f"관리자 후속 처리 오류: {e}")
        await update.effective_message.reply_text("❗ 관리자 명령 처리 중 오류가 발생했습니다.")
        return True  # 오류 발생시에도 처리된 것으로 간주


async def admin_followup_extended(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """확장된 관리자 후속 메시지 처리 (펫삭제/장비삭제/인벤토리초기화/데이터초기화)"""
    try:
        admin_id = update.effective_user.id
        message_text = update.message.text.strip()

        # 기존 처리들 먼저 확인
        basic_handled = await admin_followup(update, context)
        if basic_handled:
            return True

        # 펫 삭제 처리
        if admin_id in state.pending_pet_remove:
            target_id = state.pending_pet_remove.pop(admin_id)
            target_user = database.get_user(target_id)
            pets = target_user.get("pets_owned", [])

            if message_text.lower() == "all":
                # 모든 펫 삭제
                target_user["pets_owned"] = []
                target_user["pet_equipped"] = {}
                database.save_user(target_id)
                await update.message.reply_text(f"✅ {target_user.get('tag', 'Unknown')}님의 모든 펫이 삭제되었습니다.")
            else:
                try:
                    pet_index = int(message_text) - 1
                    if 0 <= pet_index < len(pets):
                        removed_pet = pets.pop(pet_index)
                        pet_name = removed_pet.get('name', '이름없음') if isinstance(removed_pet, dict) else '알 수 없는 펫'

                        # 장착된 펫이면 해제
                        equipped_pet = target_user.get("pet_equipped", {})
                        if (isinstance(equipped_pet, dict) and isinstance(removed_pet, dict) and
                            equipped_pet.get('name') == removed_pet.get('name')):
                            target_user["pet_equipped"] = {}

                        database.save_user(target_id)
                        await update.message.reply_text(f"✅ {target_user.get('tag', 'Unknown')}님의 펫 '{pet_name}'이 삭제되었습니다.")
                    else:
                        await update.message.reply_text("❗ 잘못된 펫 번호입니다.")
                except ValueError:
                    await update.message.reply_text("❗ 올바른 번호를 입력하세요.")
            return True

        # 장비 삭제 처리
        if admin_id in state.pending_equipment_remove:
            target_id = state.pending_equipment_remove.pop(admin_id)
            target_user = database.get_user(target_id)

            if message_text.lower() == "rods":
                target_user["rods_owned"] = ["나무 낚싯대"]  # 기본 낚싯대만 남김
                target_user["equipment"]["rod"] = "나무 낚싯대"
                database.save_user(target_id)
                await update.message.reply_text(f"✅ {target_user.get('tag', 'Unknown')}님의 모든 낚싯대가 삭제되었습니다.")
            elif message_text.lower() == "baits":
                target_user["baits_owned"] = []
                target_user["equipment"]["bait"] = None
                database.save_user(target_id)
                await update.message.reply_text(f"✅ {target_user.get('tag', 'Unknown')}님의 모든 미끼가 삭제되었습니다.")
            elif message_text.lower() == "all":
                target_user["rods_owned"] = ["나무 낚싯대"]
                target_user["baits_owned"] = []
                target_user["equipment"] = {"rod": "나무 낚싯대", "bait": None}
                database.save_user(target_id)
                await update.message.reply_text(f"✅ {target_user.get('tag', 'Unknown')}님의 모든 장비가 삭제되었습니다.")
            else:
                await update.message.reply_text("❗ 올바른 옵션을 입력하세요. (rods/baits/all)")
            return True

        # 인벤토리 초기화 처리
        if admin_id in state.pending_inventory_clear:
            target_id = state.pending_inventory_clear.pop(admin_id)
            target_user = database.get_user(target_id)

            if message_text.lower() == "yes":
                inventory_count = len(target_user.get("inventory", []))
                target_user["inventory"] = []
                database.save_user(target_id)
                await update.message.reply_text(f"✅ {target_user.get('tag', 'Unknown')}님의 인벤토리 {inventory_count}개 아이템이 삭제되었습니다.")
            else:
                await update.message.reply_text("❌ 인벤토리 초기화가 취소되었습니다.")
            return True

        # 사용자 데이터 완전 초기화 처리
        if admin_id in state.pending_data_reset:
            target_id = state.pending_data_reset.pop(admin_id)
            target_user = database.get_user(target_id)

            if message_text == "RESET":
                # 기본 데이터로 초기화
                username = target_user.get('tag', 'Unknown')
                target_user.clear()

                # 기본 데이터 설정
                default_data = database.get_default_user_data(target_id, username)
                target_user.update(default_data)
                database.save_user(target_id)

                await update.message.reply_text(f"💣 {username}님의 모든 데이터가 초기화되었습니다.")
            else:
                await update.message.reply_text("❌ 데이터 초기화가 취소되었습니다.")
            return True

        return False

    except Exception as e:
        print(f"확장 관리자 후속 처리 오류: {e}")
        await update.effective_message.reply_text("❗ 처리 중 오류가 발생했습니다.")
        return True


def register_extended_admin_commands(application):
    """확장된 관리자 명령어 등록 (/펫삭제, /장비삭제, /인벤토리초기화, /사용자초기화, /밴)"""
    extended_admin_commands = [
        (r"^/펫삭제$", pet_delete_command),
        (r"^/장비삭제$", equipment_remove_command),
        (r"^/인벤토리초기화$", inventory_clear_command),
        (r"^/사용자초기화$", user_reset_command),
        (r"^/밴$", ban_user_command),
    ]

    for pattern, handler in extended_admin_commands:
        application.add_handler(MessageHandler(filters.Regex(pattern), handler))


@auth.admin_only
async def approve_chat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """채팅방 승인 (관리자 전용)"""
    try:
        chat_id = update.effective_chat.id
        if database.update_chat_setting(chat_id, 1):
            await update.effective_message.reply_text("✅ 이 채팅방이 승인되었습니다.", parse_mode="HTML")
        else:
            await update.effective_message.reply_text("❗ 승인 처리 중 오류가 발생했습니다.", parse_mode="HTML")
    except Exception as e:
        print(f"채팅방 승인 오류: {e}")
        await update.effective_message.reply_text("❗ 승인 처리 중 오류가 발생했습니다.", parse_mode="HTML")


@auth.admin_only
async def disapprove_chat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """채팅방 승인 해제 (관리자 전용)"""
    try:
        chat_id = update.effective_chat.id
        if database.update_chat_setting(chat_id, 0):
            await update.effective_message.reply_text("✅ 이 채팅방의 승인이 해제되었습니다.", parse_mode="HTML")
        else:
            await update.effective_message.reply_text("❗ 승인 해제 처리 중 오류가 발생했습니다.", parse_mode="HTML")
    except Exception as e:
        print(f"채팅방 승인 해제 오류: {e}")
        await update.effective_message.reply_text("❗ 승인 해제 처리 중 오류가 발생했습니다.", parse_mode="HTML")


@auth.admin_only
async def announcement_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """공지 명령어 (관리자 전용)"""
    try:
        state.pending_announcement[update.effective_user.id] = True
        await update.effective_message.reply_text("📢 공지할 메시지를 입력해주세요.")
    except Exception as e:
        print(f"공지 명령어 오류: {e}")
        await update.effective_message.reply_text("❗ 공지 설정 중 오류가 발생했습니다.")


@auth.admin_only
async def dm_broadcast_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """전체 유저(DM) + 전체 그룹에 답장한 메시지를 그대로 전달 (관리자 전용, /디엠)"""
    try:
        replied = update.message.reply_to_message
        if not replied:
            await update.effective_message.reply_text("⚠️ 전달할 메시지에 답장(reply) 형태로 /디엠을 입력하세요.")
            return

        from_chat_id = replied.chat_id
        message_id = replied.message_id

        targets = set(database.get_all_user_ids()) | set(database.get_all_approved_chats())

        success_count = 0
        fail_count = 0
        for chat_id in targets:
            try:
                await context.bot.forward_message(
                    chat_id=chat_id,
                    from_chat_id=from_chat_id,
                    message_id=message_id
                )
                success_count += 1
            except Exception as e:
                fail_count += 1
                print(f"디엠 전달 실패: {chat_id} - {e}")

        await update.effective_message.reply_text(
            f"✅ 전달 완료! (성공 {success_count}건 / 실패 {fail_count}건, 총 대상 {len(targets)}곳)"
        )
    except Exception as e:
        print(f"디엠 전달 명령어 오류: {e}")
        await update.effective_message.reply_text("❗ 전달 중 오류가 발생했습니다.")


@auth.admin_only
async def maintenance_on(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """점검 모드 활성화 (관리자 전용)"""
    try:
        state.maintenance_mode = True
        await update.effective_message.reply_text("🔧 점검 모드가 활성화되었습니다. 관리자 외 명령어는 중지됩니다.")
    except Exception as e:
        print(f"점검 모드 활성화 오류: {e}")
        await update.effective_message.reply_text("❗ 점검 모드 설정 중 오류가 발생했습니다.")


@auth.admin_only
async def maintenance_off(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """점검 모드 해제 (관리자 전용)"""
    try:
        state.maintenance_mode = False
        await update.effective_message.reply_text("✅ 점검 모드가 해제되었습니다. 명령어 사용이 가능해졌습니다.")
    except Exception as e:
        print(f"점검 모드 해제 오류: {e}")
        await update.effective_message.reply_text("❗ 점검 모드 해제 중 오류가 발생했습니다.")


@auth.admin_only
async def approved_list_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """승인된 채팅방 목록 (관리자 전용)"""
    try:
        approved_chat_ids = database.get_all_approved_chats()
        if not approved_chat_ids:
            await update.effective_message.reply_text("승인된 그룹이 없습니다.")
            return

        msgs = []
        for chat_id in approved_chat_ids:
            try:
                chat = await context.bot.get_chat(chat_id)
                name = chat.title or str(chat_id)
                msgs.append(f"{name} ({chat_id})")
            except Exception:
                msgs.append(f"{chat_id} (이름 조회 불가)")

        text = "승인된 그룹 목록:\n" + "\n".join(msgs)
        await update.effective_message.reply_text(text)
    except Exception as e:
        print(f"승인 목록 조회 오류: {e}")
        await update.effective_message.reply_text("❗ 승인 목록 조회 중 오류가 발생했습니다.")


@auth.admin_only
async def coin_give_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """코인 지급 (관리자 전용)"""
    try:
        replied = update.message.reply_to_message
        if not replied:
            await update.effective_message.reply_text("⚠️ 대상 메시지에 답장 형태로 /코인지급을 입력하세요.")
            return
        target_id = replied.from_user.id
        state.pending_coingive[update.effective_user.id] = target_id
        await update.effective_message.reply_text("💰 지급할 코인 양을 숫자로 입력해주세요.")
    except Exception as e:
        print(f"코인 지급 명령어 오류: {e}")
        await update.effective_message.reply_text("❗ 코인 지급 설정 중 오류가 발생했습니다.")


@auth.admin_only
async def coin_remove_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """코인 회수 (관리자 전용)"""
    try:
        replied = update.message.reply_to_message
        if not replied:
            await update.effective_message.reply_text("⚠️ 대상 메시지에 답장 형태로 /코인회수를 입력하세요.")
            return
        target_id = replied.from_user.id
        state.pending_coinremove[update.effective_user.id] = target_id
        await update.effective_message.reply_text("💸 회수할 코인 양을 숫자로 입력해주세요.")
    except Exception as e:
        print(f"코인 회수 명령어 오류: {e}")
        await update.effective_message.reply_text("❗ 코인 회수 설정 중 오류가 발생했습니다.")


@auth.admin_only
async def title_give_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """칭호 지급 (관리자 전용)"""
    try:
        replied = update.message.reply_to_message
        if not replied:
            await update.effective_message.reply_text("⚠️ 대상 메시지에 답장 형태로 /칭호지급 <칭호> 를 입력하세요.")
            return

        args = update.message.text.split(None, 1)
        if len(args) < 2:
            await update.effective_message.reply_text("⚠️ /칭호지급 <칭호> 형태로 입력해주세요.")
            return

        custom_title = args[1].strip()
        target_id = replied.from_user.id
        target_user = database.get_user(target_id, replied.from_user.username)

        if "custom_titles" not in target_user:
            target_user["custom_titles"] = set()
        target_user["custom_titles"].add(custom_title)
        database.save_user(target_id)

        await update.effective_message.reply_text(f"✅ {target_user.get('tag', 'Unknown')}님에게 '{custom_title}' 칭호를 지급했습니다.")
    except Exception as e:
        print(f"칭호 지급 오류: {e}")
        await update.effective_message.reply_text("❗ 칭호 지급 중 오류가 발생했습니다.")


# =============================================================================
# 관리자 광고 관리 명령어들
# =============================================================================

@auth.admin_only
async def register_ad_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """"/광고등록 (이름)" 명령어 - 관리자가 광고 등록 (전달용)"""
    if not update.message.reply_to_message:
        await update.effective_message.reply_text("❗ 등록할 광고 메시지에 답장으로 사용해주세요.")
        return

    try:
        command_parts = update.message.text.split()
        if len(command_parts) < 2:
            await update.effective_message.reply_text("❗ 사용법: /광고등록 (광고이름)")
            return

        ad_name = " ".join(command_parts[1:])
        replied_msg = update.message.reply_to_message
        ad_content = replied_msg.text

        if not ad_content:
            await update.effective_message.reply_text("❗ 텍스트 메시지만 광고로 등록할 수 있습니다.")
            return

        ads.save_ad_to_db(
            name=ad_name,
            content=ad_content,
            chat_id=replied_msg.chat.id,
            message_id=replied_msg.message_id
        )

        await update.effective_message.reply_text(
            f"✅ 광고 '{ad_name}'이(가) 성공적으로 등록되었습니다!\n"
            f"📨 원본 메시지 정보가 저장되어 전달로 발송됩니다."
        )

    except Exception as e:
        print(f"광고 등록 오류: {e}")
        await update.effective_message.reply_text(f"❗ 광고 등록 중 오류가 발생했습니다: {str(e)}")


@auth.admin_only
async def ad_list_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """"/광고리스트" 명령어 - 등록된 광고 목록 표시 (안전한 처리)"""
    if not state.ad_list:
        await update.effective_message.reply_text("📺 등록된 광고가 없습니다.")
        return

    try:
        ad_text = "📺 등록된 광고 목록\n\n"
        for i, (name, data) in enumerate(state.ad_list.items(), 1):
            # 안전한 텍스트 처리
            safe_name = name.replace('*', '\\*').replace('_', '\\_').replace('[', '\\[').replace(']', '\\]')
            ad_text += f"{i}. {safe_name}\n"
            ad_text += f"   총 조회수: {data['total_views']:,}회\n"
            ad_text += f"   오늘 조회수: {data['daily_views']:,}회\n\n"

        # parse_mode 제거하여 안전하게 전송
        await update.effective_message.reply_text(ad_text)

    except Exception as e:
        print(f"광고 목록 조회 오류: {e}")
        await update.effective_message.reply_text("❗ 광고 목록을 조회할 수 없습니다.")


@auth.admin_only
async def delete_ad_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """"/광고삭제 (이름)" 명령어 - 광고 삭제"""
    try:
        command_parts = update.message.text.split()
        if len(command_parts) < 2:
            await update.effective_message.reply_text("❗ 사용법: /광고삭제 (광고이름)")
            return

        ad_name = " ".join(command_parts[1:])

        if ad_name not in state.ad_list:
            await update.effective_message.reply_text(f"❗ '{ad_name}' 광고를 찾을 수 없습니다.")
            return

        ads.delete_ad_from_db(ad_name)

        await update.effective_message.reply_text(
            f"✅ 광고 '{ad_name}'이(가) 성공적으로 삭제되었습니다!"
        )

    except Exception as e:
        await update.effective_message.reply_text(f"❗ 광고 삭제 중 오류가 발생했습니다: {str(e)}")


@auth.admin_only
async def ad_info_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """"/광고정보 (이름)" 명령어 - 광고 상세 정보 (안전한 처리)"""
    try:
        command_parts = update.message.text.split()
        if len(command_parts) < 2:
            await update.effective_message.reply_text("❗ 사용법: /광고정보 (광고이름)")
            return

        ad_name = " ".join(command_parts[1:])

        if ad_name not in state.ad_list:
            await update.effective_message.reply_text(f"❗ '{ad_name}' 광고를 찾을 수 없습니다.")
            return

        ad_data = state.ad_list[ad_name]

        # 안전한 텍스트 처리 (마크다운 특수문자 이스케이프)
        safe_name = ad_name.replace('*', '\\*').replace('_', '\\_').replace('[', '\\[').replace(']', '\\]')
        safe_content = ad_data['content'][:100].replace('*', '\\*').replace('_', '\\_').replace('[', '\\[').replace(']', '\\]')

        info_text = f"📊 광고 정보: {safe_name}\n\n"
        info_text += f"📅 등록일: {ad_data['registered_date'][:10]}\n"
        info_text += f"👀 총 조회수: {ad_data['total_views']:,}회\n"
        info_text += f"📈 오늘 조회수: {ad_data['daily_views']:,}회\n\n"
        info_text += f"📝 광고 내용:\n{safe_content}..."

        # parse_mode 제거하여 안전하게 전송
        await update.effective_message.reply_text(info_text)

    except Exception as e:
        print(f"광고 정보 조회 오류: {e}")
        await update.effective_message.reply_text("❗ 광고 정보를 조회할 수 없습니다. 데이터 손상일 수 있습니다.")


@auth.admin_only
async def emergency_fix_ads_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """긴급 광고 데이터 정리 (관리자 전용)"""
    try:
        fixed_count = 0
        broken_ads = []

        # 모든 광고 데이터 검사 및 수정
        for ad_name, ad_data in list(state.ad_list.items()):
            try:
                # 콘텐츠 안전성 테스트
                test_content = ad_data.get('content', '')
                test_content.encode('utf-8').decode('utf-8')

            except (UnicodeDecodeError, UnicodeEncodeError) as e:
                print(f"문제 광고 발견: {ad_name} - {e}")
                broken_ads.append(ad_name)

                # 안전한 버전으로 교체
                safe_content = str(ad_data.get('content', '')).encode('utf-8', errors='replace').decode('utf-8')
                safe_name = str(ad_name).encode('utf-8', errors='replace').decode('utf-8')

                # 데이터베이스 업데이트
                ads.save_ad_to_db(safe_name, safe_content,
                                   ad_data.get('original_chat_id'),
                                   ad_data.get('original_message_id'))
                fixed_count += 1

        if broken_ads:
            await update.effective_message.reply_text(
                f"🔧 광고 데이터 정리 완료\n"
                f"수정된 광고: {fixed_count}개\n"
                f"문제 광고들: {', '.join(broken_ads[:5])}"
            )
        else:
            await update.effective_message.reply_text("✅ 모든 광고 데이터가 정상입니다.")

    except Exception as e:
        await update.effective_message.reply_text(f"❗ 긴급 수정 중 오류: {e}")
