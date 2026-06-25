# -*- coding: utf-8 -*-
"""
NAGSI Fishing Bot - 낚시/PVP/펫 게임 로직.

원본 fishing9.py "파트 3/9" 섹션에서 분리됨. 이 모듈은 텔레그램 객체를
직접 다루지 않는 순수 게임 로직만 담는다 (Update/콜백 처리는
fishing_commands.py/fishing_callbacks.py에서 이 모듈의 함수를 호출한다).

원본에 있던 log_activity()의 두 번째 정의(파트 3 쪽)는 파트 2 쪽 정의와
완전히 동일한 복붙 중복이라 제외했다 (fishing_database.log_activity 사용).
"""

import datetime
import random

import buff_system_telegram

import fishing_config as config
import fishing_database as database
import fishing_state as state


def do_fishing(user: dict, chat_id: int = None) -> str:
    """낚시 실행 (버프 시스템 완전 적용 + 디버깅 버전)"""
    print(f"🎣 [DO_FISHING] 시작! user_id={user.get('id')}, chat_id={chat_id}")

    try:
        # 변수 초기화
        legendary_skill_message = ""
        athena_forced_rarity = None

        now = datetime.datetime.now()
        rod = config.safe_get(user, "equipment", {}).get("rod", "나무 낚싯대")
        print(f"🎣 [DO_FISHING] 낚싯대: {rod}")

        # 낚싯대 데이터 안전하게 가져오기
        rod_data = config.fishing_rods.get(rod, config.fishing_rods["나무 낚싯대"])
        cooldown = rod_data.get("쿨타임", 90)
        print(f"🎣 [DO_FISHING] 쿨타임: {cooldown}초")

        # 쿨타임 체크
        last_fishing = user.get("last_fishing_time")
        if last_fishing is not None:
            try:
                last_time = datetime.datetime.fromisoformat(last_fishing)
                elapsed = (now - last_time).total_seconds()
                if elapsed < cooldown:
                    remain = int(cooldown - elapsed)
                    print(f"🎣 [DO_FISHING] 쿨타임 중: {remain}초 남음")
                    return f"COOLDOWN:{remain}"
            except (ValueError, TypeError, AttributeError):
                print(f"🎣 [DO_FISHING] 쿨타임 파싱 오류, 무시하고 진행")
                pass

        user["last_fishing_time"] = now.isoformat()
        print(f"🎣 [DO_FISHING] 쿨타임 통과, 낚시 시작")

        # 기본 성공률 계산
        success_chance = 90
        current_bait = config.safe_get_nested(user, ["equipment", "bait"])
        if current_bait and current_bait in config.baits:
            success_chance += config.baits[current_bait].get("success_bonus", 0)
        print(f"🎣 [DO_FISHING] 기본 성공 확률: {success_chance}%")

        # 펫 추가 낚시 확률 계산
        pet_equipped = user.get("pet_equipped")
        pet_fish_chance = 0
        additional_fish_guaranteed = False

        if pet_equipped and isinstance(pet_equipped, dict):
            pet_rarity = pet_equipped.get("rarity", "일반")
            pet_name = pet_equipped.get("name", "")
            print(f"🎣 [DO_FISHING] 장착된 펫: {pet_name} ({pet_rarity})")

            # 펫 등급별 추가 낚시 확률 (레전드 등급 추가)
            pet_chances = {
                "일반": 10, "희귀": 15, "전설": 20, "신화": 25,
                "초월": 30, "초신성": 50, "레전드": 75
            }
            pet_fish_chance = pet_chances.get(pet_rarity, 0)

            # 특수 펫 보장 추가 낚시
            if (pet_rarity == "초신성" and pet_name == "아누비스") or \
               (pet_rarity == "레전드" and pet_name == "포세이돈"):
                additional_fish_guaranteed = True
                print(f"🎣 [DO_FISHING] 특수 펫 추가 낚시 보장: {pet_name}")
        else:
            print(f"🎣 [DO_FISHING] 펫 미장착")

        # 1. 하데스 저주 확인 (낚시 금지)
        try:
            if state.legendary_functions:
                if state.legendary_functions["is_user_cursed"](user.get("id")):
                    print(f"🎣 [DO_FISHING] 하데스 저주로 낚시 금지")
                    return "💀 저승의 저주로 인하여 낚시가 금지되었습니다."
        except:
            pass

        # 2. 기본 낚시 성공/실패 판정
        roll = random.uniform(0, 100)
        fishing_failed = roll > success_chance
        print(f"🎣 [DO_FISHING] 성공 판정: {roll:.2f} <= {success_chance}% = {'성공' if not fishing_failed else '실패'}")

        # 3. 포세이돈 바다의 분노 확인 (실패 -> 성공)
        try:
            if fishing_failed and state.legendary_functions:
                if state.legendary_functions["is_poseidon_rage_active"](chat_id):
                    fishing_failed = False
                    legendary_skill_message = "🌊 바다의 분노로 인해 낚시가 성공했습니다!"
                    print(f"🎣 [DO_FISHING] 포세이돈 분노로 실패->성공")
        except:
            pass

        # 4. 낚시 실패시 여기서 종료
        if fishing_failed:
            failure_msg = f"❗ 낚시 실패! (성공률: {success_chance}%, 롤: {roll:.2f})\n다시 시도해보세요."
            print(f"🎣 [DO_FISHING] 최종 실패")
            return failure_msg

        print(f"🎣 [DO_FISHING] 낚시 성공! 물고기 선택 중...")

        # 5. 아테나 통찰 효과 확인 (낚시 성공 후)
        try:
            if state.legendary_functions:
                if state.legendary_functions["is_athena_insight_active"](user.get("id")):
                    athena_forced_rarity = random.choice(["초월", "초신성"])
                    if not legendary_skill_message:
                        legendary_skill_message = "🛡️ 전략적 통찰로 인해 고급 물고기를 발견했습니다!"
                    print(f"🎣 [DO_FISHING] 아테나 통찰 발동: {athena_forced_rarity}")
        except:
            pass

        # 보스 물고기 체크 (낚시 성공 후)
        probs = config.fishing_rod_probs.get(rod, config.fishing_rod_probs["나무 낚싯대"])
        boss_chance = probs.get("보스", 0)
        boss_roll = random.uniform(0, 100)
        print(f"🎣 [DO_FISHING] 보스 체크: {boss_roll:.3f} <= {boss_chance}% = {'보스!' if boss_roll <= boss_chance else '일반'}")

        if boss_roll <= boss_chance:
            print(f"🎣 [DO_FISHING] 보스 물고기 조우!")
            return handle_boss_fish_encounter(user, pet_equipped)

        # 물고기 등급 결정
        if athena_forced_rarity:
            rarity = athena_forced_rarity
            print(f"🎣 [DO_FISHING] 아테나 강제 등급: {rarity}")
        else:
            rarities_list = list(probs.keys())
            weights = list(probs.values())
            # 보스 제외하고 선택
            if "보스" in rarities_list:
                boss_index = rarities_list.index("보스")
                rarities_list.pop(boss_index)
                weights.pop(boss_index)
            rarity = random.choices(rarities_list, weights=weights, k=1)[0]
            print(f"🎣 [DO_FISHING] 물고기 등급: {rarity}")

        # 일반 물고기 생성
        fish_list = config.fish_names_by_rarity.get(rarity, ["기본물고기"])
        fish_name = random.choice(fish_list)
        print(f"🎣 [DO_FISHING] 선택된 물고기: {fish_name}")

        price_range = config.price_ranges.get(rarity, (1000, 2000))
        base_price = (random.randint(price_range[0], price_range[1]) // 1000) * 1000
        final_price = apply_pet_sell_bonus(base_price, pet_equipped)
        print(f"🎣 [DO_FISHING] 가격: {base_price:,} -> {final_price:,} (펫 보너스)")

        # 경험치 계산 (레전드 등급 추가)
        xp_gain = 1
        if pet_equipped and isinstance(pet_equipped, dict):
            pet_rarity = pet_equipped.get("rarity", "일반")
            if pet_rarity == "초신성":
                xp_gain += 9
            elif pet_rarity == "레전드":
                xp_gain += 15
            else:
                xp_bonuses = {"일반": 1, "희귀": 2, "전설": 3, "신화": 4, "초월": 5}
                xp_gain += xp_bonuses.get(pet_rarity, 0)
        print(f"🎣 [DO_FISHING] 기본 경험치: {xp_gain}")

        # 🔥🔥🔥 버프 시스템 적용 (완전 수정 + 디버깅) 🔥🔥🔥
        original_xp = xp_gain
        original_gold = final_price

        print(f"🔥 [BUFF] 버프 적용 시작 - chat_id={chat_id}")

        if chat_id:
            try:
                print(f"🔥 [BUFF] buff_system 인스턴스: {hasattr(buff_system_telegram, 'buff_system')}")
                if hasattr(buff_system_telegram, 'buff_system'):
                    print(f"🔥 [BUFF] apply_buffs 함수 호출 중...")
                    xp_gain, final_price = buff_system_telegram.buff_system.apply_buffs(
                        chat_id, xp_gain, final_price
                    )
                    print(f"🔥 [BUFF] 버프 적용 완료!")
                    print(f"🔥 [BUFF] XP: {original_xp} -> {xp_gain}")
                    print(f"🔥 [BUFF] 골드: {original_gold:,} -> {final_price:,}")
                else:
                    print(f"🔥 [BUFF] buff_system 인스턴스 없음")
            except Exception as e:
                print(f"🔥 [BUFF] 버프 적용 오류: {e}")
                import traceback
                traceback.print_exc()
                # 버프 적용 실패시 원래 값 유지
                pass
        else:
            print(f"🔥 [BUFF] chat_id가 None이므로 버프 적용 안함")

        # 물고기 인벤토리에 추가 (버프 적용된 가격으로!)
        fish = {"name": fish_name, "rarity": rarity, "price": final_price}
        if "inventory" not in user:
            user["inventory"] = []
        user["inventory"].append(fish)
        print(f"🎣 [DO_FISHING] 인벤토리에 추가: {fish}")

        # 사용자 데이터 업데이트 (버프 적용된 값 사용)
        user["xp"] = user.get("xp", 0) + xp_gain
        user["total_gold_earned"] = user.get("total_gold_earned", 0) + final_price
        user["fishing_count"] = user.get("fishing_count", 0) + 1
        print(f"🎣 [DO_FISHING] 사용자 데이터 업데이트: XP +{xp_gain}, 골드 +{final_price:,}")

        # 🔥 보너스 물고기 체크 (버프 시스템) - 중복 적용 수정!
        bonus_buff_msg = ""
        if chat_id:
            try:
                print(f"🔥 [BONUS] 보너스 물고기 체크 중...")
                if hasattr(buff_system_telegram, 'buff_system'):
                    if buff_system_telegram.buff_system.should_give_bonus(chat_id):
                        print(f"🔥 [BONUS] 보너스 물고기 지급!")
                        # 보너스 물고기 추가 (같은 물고기)
                        bonus_fish = {"name": fish_name, "rarity": rarity, "price": final_price}
                        user["inventory"].append(bonus_fish)
                        # 🔥 골드 중복 적용 방지: 보너스 물고기 골드만 추가
                        user["total_gold_earned"] += final_price  # get()으로 다시 가져오지 않음
                        bonus_buff_msg = "\n🎉 <b>버프 효과로 보너스 물고기 획득!</b>"
                        print(f"🔥 [BONUS] 보너스 물고기 지급 완료! 추가 골드: {final_price:,}")
                    else:
                        print(f"🔥 [BONUS] 보너스 버프 비활성")
            except Exception as e:
                print(f"🔥 [BONUS] 보너스 체크 오류: {e}")

        # 컬렉션 안전하게 추가
        if "collection" not in user:
            user["collection"] = set()
        if not isinstance(user["collection"], set):
            user["collection"] = set(user["collection"]) if isinstance(user["collection"], list) else set()
        user["collection"].add(fish_name)

        # 펫 추가 낚시 체크
        additional_fish = []

        # 보장된 추가 낚시 (아누비스, 포세이돈)
        if additional_fish_guaranteed:
            add_fish = {"name": fish_name, "rarity": rarity, "price": final_price}
            user["inventory"].append(add_fish)
            user["total_gold_earned"] += final_price

            if pet_equipped.get("name") == "아누비스":
                additional_fish.append("🐾 아누비스 능력: 추가 물고기 보장!")
            elif pet_equipped.get("name") == "포세이돈":
                additional_fish.append("🔱 포세이돈의 바다 지배력으로 추가 물고기를 획득했습니다!")
            print(f"🎣 [DO_FISHING] 특수 펫 추가 낚시 완료")

        # 일반 펫의 확률적 추가 낚시
        elif pet_fish_chance > 0:
            pet_fish_roll = random.uniform(0, 100)
            print(f"🎣 [DO_FISHING] 펫 추가 낚시 체크: {pet_fish_roll:.2f} <= {pet_fish_chance}%")
            if pet_fish_roll <= pet_fish_chance:
                add_fish = {"name": fish_name, "rarity": rarity, "price": final_price}
                user["inventory"].append(add_fish)
                user["total_gold_earned"] += final_price

                if pet_equipped.get("rarity") == "레전드":
                    additional_fish.append("🔱 레전드 펫이 추가로 같은 물고기를 낚았습니다!")
                else:
                    additional_fish.append("🐾 펫이 추가로 같은 물고기를 낚았습니다!")
                print(f"🎣 [DO_FISHING] 펫 추가 낚시 성공!")

        # 레벨업 체크
        leveled_up = database.level_up(user)
        disp_title = config.get_display_title(user)

        # 🔥 결과 메시지 생성 (버프 표시 완전 구현)
        msg = (
            "<b>🎣 낚시 결과</b>\n"
            f"┌ 물고기: <b>{fish_name}</b> ({rarity})\n"
            f"├ 판매가: {final_price:,}골드"
        )

        # 펫 판매 보너스 표시
        if final_price != base_price:
            bonus_percent = int((final_price / base_price - 1) * 100)
            msg += f" (+{bonus_percent}% 펫 보너스)"

        # 🔥 버프 효과 표시
        if chat_id and final_price > original_gold:
            buff_bonus = final_price - original_gold
            msg += f" → <b>{final_price:,}골드</b> ✨ (+{buff_bonus:,} 버프)"
            print(f"🔥 [RESULT] 골드 버프 표시됨: +{buff_bonus:,}")

        msg += f"\n└ 경험치: +{xp_gain}"

        # 경험치 버프 표시
        if chat_id and xp_gain > original_xp:
            xp_bonus = xp_gain - original_xp
            msg += f" → <b>+{xp_gain}</b> ✨ (+{xp_bonus} 버프)"
            print(f"🔥 [RESULT] 경험치 버프 표시됨: +{xp_bonus}")

        msg += f" (총 XP: {user['xp']:,})"

        # 추가 메시지들
        if leveled_up:
            msg += f"\n⭐ 레벨업! Lv.{user['level']:,} ({disp_title})"

        if legendary_skill_message:
            msg += f"\n{legendary_skill_message}"

        # 버프 보너스 메시지 추가
        msg += bonus_buff_msg

        # 추가 물고기 메시지
        for add_msg in additional_fish:
            msg += f"\n{add_msg}"

        print(f"🎣 [DO_FISHING] 완료! 최종 메시지 길이: {len(msg)}")
        return msg

    except Exception as e:
        print(f"🎣 [DO_FISHING] 치명적 오류: {e}")
        import traceback
        traceback.print_exc()
        return "❗ 낚시 중 오류가 발생했습니다. 잠시 후 다시 시도해주세요."


def handle_boss_fish_encounter(user: dict, pet_equipped: dict) -> str:
    """보스 물고기 조우 처리 (안전한 접근)"""
    try:
        boss_list = config.fish_names_by_rarity.get("보스", ["미지의 보스"])
        boss_name = random.choice(boss_list)

        # 펫이 없으면 자동 실패
        if not pet_equipped or not isinstance(pet_equipped, dict):
            msg = (
                f"🔥 <b>보스 물고기 등장!</b>\n"
                f"💀 {boss_name}이(가) 나타났습니다!\n"
                f"❗ 펫이 없어서 도망갔습니다..."
            )
            return msg

        # 펫 공격력 계산
        pet_attack = calculate_pet_total_attack(user, pet_equipped)

        # 보스 포획 확률 계산
        base_catch_rate = 20
        attack_bonus = max(0, pet_attack // 200)
        catch_rate = min(100, base_catch_rate + attack_bonus)

        # 초신성 펫 아톰의 특수 능력
        pet_rarity = pet_equipped.get("rarity", "일반")
        pet_name = pet_equipped.get("name", "")
        if pet_rarity == "초신성" and pet_name == "아톰":
            catch_rate = 100

        # 포획 시도
        roll = random.uniform(0, 100)
        success = roll <= catch_rate

        if success:
            # 보스 물고기 포획 성공
            boss_price = 3000000
            final_price = apply_pet_sell_bonus(boss_price, pet_equipped)

            boss_fish = {"name": boss_name, "rarity": "보스", "price": final_price}

            # 인벤토리에 안전하게 추가
            if "inventory" not in user:
                user["inventory"] = []
            user["inventory"].append(boss_fish)

            user["total_gold_earned"] = user.get("total_gold_earned", 0) + final_price

            # 컬렉션에 안전하게 추가
            if "collection" not in user:
                user["collection"] = set()
            if not isinstance(user["collection"], set):
                user["collection"] = set(user["collection"]) if isinstance(user["collection"], list) else set()
            user["collection"].add(boss_name)

            # 보스 잡은 횟수 기록 안전하게
            if "boss_fish_caught" not in user:
                user["boss_fish_caught"] = {}
            user["boss_fish_caught"][boss_name] = user["boss_fish_caught"].get(boss_name, 0) + 1

            msg = (
                f"🔥 <b>보스 물고기 포획 성공!</b>\n"
                f"👑 {boss_name} 격퇴!\n"
                f"💰 보상: {final_price:,}골드\n"
                f"⚔️ 펫 공격력: {pet_attack}\n"
                f"🎯 포획 확률: {catch_rate}%"
            )

            if final_price != boss_price:
                bonus_percent = int((final_price / boss_price - 1) * 100)
                msg += f" (+{bonus_percent}% 보너스)"

        else:
            # 보스 물고기 포획 실패
            msg = (
                f"🔥 <b>보스 물고기 등장!</b>\n"
                f"💀 {boss_name}이(가) 나타났습니다!\n"
                f"⚔️ 펫 공격력: {pet_attack}\n"
                f"🎯 포획 확률: {catch_rate}%\n"
                f"❌ 포획 실패... 도망갔습니다!"
            )

        return msg

    except Exception as e:
        print(f"보스 물고기 조우 오류: {e}")
        return "🔥 보스 물고기가 나타났지만 시스템 오류로 도망갔습니다!"


def apply_pet_sell_bonus(base_price: int, pet_equipped: dict) -> int:
    """펫의 판매 보너스 적용 (안전한 접근)"""
    try:
        if not pet_equipped or not isinstance(pet_equipped, dict):
            return base_price

        if pet_equipped.get("rarity") != "초신성":
            return base_price

        pet_name = pet_equipped.get("name", "")
        bonus_percent = 0

        # 초신성 펫별 판매 보너스
        if pet_name == "라":
            bonus_percent = 20
        elif pet_name == "호루스":
            bonus_percent = 20
        elif pet_name == "세트":
            bonus_percent = 70

        if bonus_percent > 0:
            return int(base_price * (1 + bonus_percent / 100))

        return base_price

    except Exception as e:
        print(f"판매 보너스 계산 오류: {e}")
        return base_price


# 펫 스탯 계산 함수들 리팩토링 (중복 코드 제거)
def calculate_pet_stat_with_equipment(user: dict, pet: dict, stat_type: str, base_multipliers: dict) -> int:
    """펫 스탯 계산 통합 함수 (장비 인벤토리 시스템 반영)"""
    try:
        if not isinstance(pet, dict):
            return 5

        base_stat = pet.get(stat_type, 5)

        # 장비 보너스 계산 (수정: stats 딕셔너리에서 값 가져오기)
        equipment_bonus = 0
        pet_equipment = user.get("pet_equipment", {})

        equipment_mapping = {
            "attack": "weapon",
            "hp": "armor",
            "agility": "accessory"
        }

        stat_key_mapping = {
            "attack": "attack_bonus",
            "hp": "hp_bonus",
            "agility": "agility_bonus"
        }

        if isinstance(pet_equipment, dict):
            equipment_type = equipment_mapping.get(stat_type)
            if equipment_type:
                equipment = pet_equipment.get(equipment_type)
                if equipment and isinstance(equipment, dict):
                    # 수정: stats 딕셔너리에서 보너스 값 가져오기
                    bonus_percent = equipment.get("stats", {}).get(stat_key_mapping[stat_type], 0)
                    if bonus_percent > 0:
                        equipment_bonus += int(base_stat * bonus_percent / 100)

        # 세트 효과
        set_bonus = 0
        if isinstance(pet_equipment, dict):
            weapon_grade = config.safe_get_nested(pet_equipment, ["weapon", "rarity"])
            armor_grade = config.safe_get_nested(pet_equipment, ["armor", "rarity"])
            accessory_grade = config.safe_get_nested(pet_equipment, ["accessory", "rarity"])

            if (weapon_grade and armor_grade and accessory_grade and
                weapon_grade == armor_grade == accessory_grade):
                set_bonus = int((base_stat + equipment_bonus) * 0.1)

        # 초신성 펫 보너스
        supernova_bonus = 0
        if pet.get("rarity") == "초신성":
            pet_name = pet.get("name", "")
            if pet_name in base_multipliers:
                supernova_bonus = int(base_stat * (base_multipliers[pet_name] - 1))

        total = base_stat + equipment_bonus + set_bonus + supernova_bonus
        return max(1, total)

    except Exception as e:
        print(f"{stat_type} 계산 오류: {e}")
        return 5


def calculate_pet_total_attack(user: dict, pet: dict) -> int:
    """펫의 총 공격력 계산 (레전드 등급 지원)"""
    # 레전드 펫 포세이돈 보너스 적용
    if pet.get("rarity") == "레전드" and pet.get("name") == "포세이돈":
        base_multipliers = {"포세이돈": 2.0}  # 포세이돈 공격력 2배
    else:
        base_multipliers = {"아톰": 2.0}  # 기존 초신성 보너스

    return calculate_pet_stat_with_equipment(user, pet, "attack", base_multipliers)


def calculate_pet_total_hp(user: dict, pet: dict) -> int:
    """펫의 총 체력 계산 (레전드 등급 지원)"""
    # 레전드 펫 포세이돈 보너스 적용
    if pet.get("rarity") == "레전드" and pet.get("name") == "포세이돈":
        base_multipliers = {"포세이돈": 2.0}  # 포세이돈 체력 2배
    else:
        base_multipliers = {"라": 3.0}  # 기존 초신성 보너스

    return calculate_pet_stat_with_equipment(user, pet, "hp", base_multipliers)


def calculate_pet_total_agility(user: dict, pet: dict) -> int:
    """펫의 총 민첩성 계산"""
    base_multipliers = {"호루스": 4.0}  # 기존 초신성 보너스만
    return calculate_pet_stat_with_equipment(user, pet, "agility", base_multipliers)


# =============================================================================
# PVP 시스템 (기존 + 일일 제한 + 장비 보너스 + 오류 수정)
# =============================================================================

def can_start_pvp(user: dict, target_id: int) -> tuple:
    """PVP 시작 가능 여부 체크 (안전한 접근)"""
    try:
        # 쿨타임 체크 (1시간)
        last_pvp = user.get("last_pvp_time")
        if last_pvp is not None:
            try:
                last_time = datetime.datetime.fromisoformat(last_pvp)
                elapsed = (datetime.datetime.now() - last_time).total_seconds()
                if elapsed < 3600:  # 1시간
                    remain = int(3600 - elapsed)
                    return False, f"⚠️ 전투 쿨타임이 {remain}초 남았습니다."
            except (ValueError, TypeError, AttributeError):
                # 잘못된 시간 형식인 경우 무시
                pass

        # 펫 장착 체크
        pet_equipped = user.get("pet_equipped")
        if not pet_equipped or not isinstance(pet_equipped, dict):
            return False, "❗ 당신은 펫을 장착하고 있지 않습니다. /펫 명령어로 장착하세요."

        # 일일 전투 제한 체크
        can_battle, limit_msg = database.check_daily_pvp_limit(user["id"], target_id)
        if not can_battle:
            return False, limit_msg

        return True, "OK"

    except Exception as e:
        print(f"PVP 시작 가능 여부 체크 오류: {e}")
        return False, "전투 시스템 오류가 발생했습니다."


def create_pvp_battle(attacker: dict, defender: dict) -> tuple:
    """PVP 전투 생성 (안전한 접근)"""
    try:
        attacker_id = attacker.get("id")
        defender_id = defender.get("id")

        if not attacker_id or not defender_id:
            return False, "❗ 사용자 정보가 올바르지 않습니다.", ""

        # 자기 자신과의 전투 방지
        if attacker_id == defender_id:
            return False, "❗ 자기 자신과는 전투할 수 없습니다.", ""

        # 상대방 펫 체크
        defender_pet = defender.get("pet_equipped")
        if not defender_pet or not isinstance(defender_pet, dict):
            return False, "❗ 상대는 펫을 장착하고 있지 않습니다. 전투 불가!", ""

        # 전투 ID 생성
        fight_id = f"{attacker_id}_{defender_id}_{int(datetime.datetime.now().timestamp())}"

        # 전투 정보 저장
        state.pending_pvps[fight_id] = {
            "attacker_id": attacker_id,
            "defender_id": defender_id,
            "created_at": datetime.datetime.now()
        }

        # 일일 전투 횟수 업데이트
        database.update_daily_pvp_count(attacker_id, defender_id)

        # 공격자 쿨타임 설정
        attacker["last_pvp_time"] = datetime.datetime.now().isoformat()

        success_msg = (
            f"📢 <b>전투 요청 완료!</b>\n"
            f"5분 후에 결과가 발표됩니다.\n"
            f"(신청자: @{attacker.get('tag', 'Unknown')}, 대상: @{defender.get('tag', 'Unknown')})"
        )

        return True, success_msg, fight_id

    except Exception as e:
        print(f"PVP 전투 생성 오류: {e}")
        return False, "전투 생성 중 오류가 발생했습니다.", ""


def execute_pvp_battle(fight_id: str, attacker: dict, defender: dict) -> str:
    """PVP 전투 실행 (무한루프 방지 강화)"""
    try:
        # 전투 정보 제거
        if fight_id in state.pending_pvps:
            del state.pending_pvps[fight_id]

        petA = attacker.get("pet_equipped")
        petB = defender.get("pet_equipped")

        # 펫 유효성 재확인
        if not petA or not isinstance(petA, dict) or not petB or not isinstance(petB, dict):
            return (
                f"🤔 전투 무효!\n"
                f"└ @{attacker.get('tag', 'Unknown')} / @{defender.get('tag', 'Unknown')} 중 한 명이 펫이 없습니다."
            )

        # 전투력 계산
        A_attack = calculate_pet_total_attack(attacker, petA) * 200
        A_hp = calculate_pet_total_hp(attacker, petA) * 1000
        A_agility = calculate_pet_total_agility(attacker, petA) * 200

        B_attack = calculate_pet_total_attack(defender, petB) * 200
        B_hp = calculate_pet_total_hp(defender, petB) * 1000
        B_agility = calculate_pet_total_agility(defender, petB) * 200

        # 선공 결정
        if A_agility > B_agility:
            turn = "A"
        elif A_agility < B_agility:
            turn = "B"
        else:
            turn = random.choice(["A", "B"])

        # 회피율 계산 (최대 10%)
        A_evade_rate = min(A_agility // 1000, 10)
        B_evade_rate = min(B_agility // 1000, 10)

        # 전투 시뮬레이션
        max_turns = 200
        turn_count = 0
        initial_A_hp = A_hp
        initial_B_hp = B_hp

        while A_hp > 0 and B_hp > 0 and turn_count < max_turns:
            turn_count += 1

            if turn == "A":
                # A가 B를 공격
                if random.randint(1, 100) <= B_evade_rate:
                    pass  # 회피
                else:
                    B_hp = max(0, B_hp - A_attack)
                turn = "B"
            else:
                # B가 A를 공격
                if random.randint(1, 100) <= A_evade_rate:
                    pass  # 회피
                else:
                    A_hp = max(0, A_hp - B_attack)
                turn = "A"

            # 추가 종료 조건: 데미지가 전혀 없는 경우
            if turn_count > 50 and A_hp == initial_A_hp and B_hp == initial_B_hp:
                break

        # 승부 결정
        if A_hp <= 0 and B_hp <= 0:
            result_msg = "무승부"
            winner_id = None
        elif A_hp <= 0:
            result_msg = f"@{defender.get('tag', 'Unknown')} 승리!"
            winner_id = defender.get("id")
        elif B_hp <= 0:
            result_msg = f"@{attacker.get('tag', 'Unknown')} 승리!"
            winner_id = attacker.get("id")
        else:
            # 시간 초과시 HP가 높은 쪽 승리
            if A_hp > B_hp:
                result_msg = f"@{attacker.get('tag', 'Unknown')} 승리! (시간 초과)"
                winner_id = attacker.get("id")
            elif B_hp > A_hp:
                result_msg = f"@{defender.get('tag', 'Unknown')} 승리! (시간 초과)"
                winner_id = defender.get("id")
            else:
                result_msg = "무승부 (시간 초과)"
                winner_id = None

        # 전적 업데이트 (안전하게)
        attacker["pvp_count"] = attacker.get("pvp_count", 0) + 1
        defender["pvp_count"] = defender.get("pvp_count", 0) + 1

        if winner_id == attacker.get("id"):
            attacker["pvp_win"] = attacker.get("pvp_win", 0) + 1
            defender["pvp_lose"] = defender.get("pvp_lose", 0) + 1
        elif winner_id == defender.get("id"):
            defender["pvp_win"] = defender.get("pvp_win", 0) + 1
            attacker["pvp_lose"] = attacker.get("pvp_lose", 0) + 1

        # 전투 기록 저장
        battle_data = {
            "attacker_pet": petA,
            "defender_pet": petB,
            "final_hp": {"A": max(0, A_hp), "B": max(0, B_hp)},
            "turns": turn_count,
            "equipment_used": {
                "attacker": attacker.get("pet_equipment", {}),
                "defender": defender.get("pet_equipment", {})
            }
        }
        database.record_pvp_battle(attacker.get("id"), defender.get("id"), winner_id, battle_data)

        # 결과 메시지 생성
        text = (
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"       ⚔️ 전투 결과 발표 ⚔️\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"🔹 도전자: @{attacker.get('tag', 'Unknown')}\n"
            f"🔹 방어자: @{defender.get('tag', 'Unknown')}\n"
            f"----------------------------\n"
            f"{result_msg}\n"
            f"----------------------------\n"
            f"🔥 전투 종료! 🔥\n"
            f"━━━━━━━━━━━━━━━━━━━━"
        )

        return text

    except Exception as e:
        print(f"PVP 전투 실행 오류: {e}")
        return (
            "━━━━━━━━━━━━━━━━━━━━\n"
            "⚔️ 전투 결과 발표 ⚔️\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "❗ 전투 중 시스템 오류가 발생했습니다.\n"
            "━━━━━━━━━━━━━━━━━━━━"
        )


# =============================================================================
# 펫 관리 함수들 (기존 + 초신성 펫 + 먹이 개선 + 오류 수정)
# =============================================================================

def feed_pet_with_all_fish(user: dict) -> tuple:
    """펫에게 모든 물고기 먹이기 (안전한 접근)"""
    try:
        pet_equipped = user.get("pet_equipped")
        if not pet_equipped or not isinstance(pet_equipped, dict):
            return False, "❗ 펫이 장착되어 있지 않습니다."

        if pet_equipped.get("level", 1) >= 200:
            return False, "❗ 이 펫은 이미 만렙(200)입니다."

        # 인벤토리 확인
        inventory = user.get("inventory", [])
        if not inventory or not isinstance(inventory, list):
            return False, "❗ 인벤토리가 비어있습니다."

        # 등급별 물고기 개수 계산
        fish_count = {}
        for fish in inventory:
            if isinstance(fish, dict):
                rarity = fish.get("rarity", "일반")
                fish_count[rarity] = fish_count.get(rarity, 0) + 1

        # 경험치 계산
        feed_xp_map = {
            "일반": 5, "희귀": 8, "전설": 12,
            "신화": 17, "초월": 25, "초신성": 40, "보스": 50
        }

        total_xp = 0
        detail_msg = []

        for rarity, count in fish_count.items():
            if rarity in feed_xp_map:
                xp_per_fish = feed_xp_map[rarity]
                rarity_total_xp = count * xp_per_fish
                total_xp += rarity_total_xp
                detail_msg.append(f"{rarity}: {count}마리 → {rarity_total_xp} 경험치")

        if total_xp == 0:
            return False, "❗ 먹이로 사용할 수 있는 물고기가 없습니다."

        # 물고기 제거 및 경험치 추가
        user["inventory"] = []
        before_level = pet_equipped.get("level", 1)
        pet_equipped["xp"] = pet_equipped.get("xp", 0) + total_xp

        # 펫 레벨업 체크
        leveled = database.level_up_pet(pet_equipped)

        success_msg = (
            f"🍖 <b>전체 먹이주기 완료!</b>\n"
            f"━━━━━━━━━━━━━━━━━\n"
            + "\n".join(detail_msg) + "\n"
            f"━━━━━━━━━━━━━━━━━\n"
            f"총 경험치: +{total_xp}\n"
        )

        if leveled:
            success_msg += f"★ 펫 레벨업! Lv.{before_level} → Lv.{pet_equipped.get('level', 1)}"

        return True, success_msg

    except Exception as e:
        print(f"전체 먹이주기 오류: {e}")
        return False, "❗ 먹이주기 중 오류가 발생했습니다."


def feed_pet_with_fish(user: dict, fish_rarity: str) -> tuple:
    """펫에게 특정 등급 물고기 먹이기 (안전한 접근)"""
    try:
        pet_equipped = user.get("pet_equipped")
        if not pet_equipped or not isinstance(pet_equipped, dict):
            return False, "❗ 펫이 장착되어 있지 않습니다."

        if pet_equipped.get("level", 1) >= 200:
            return False, "❗ 이 펫은 이미 만렙(200)입니다."

        # 펫 먹이 경험치 테이블 (레전드 등급 추가)
        feed_xp_map = {
            "일반": 5, "희귀": 8, "전설": 12,
            "신화": 17, "초월": 25, "초신성": 40, "레전드": 60, "보스": 50
        }

        if fish_rarity not in feed_xp_map:
            return False, "❗ 잘못된 물고기 등급입니다."

        # 해당 등급 물고기 확인
        inventory = user.get("inventory", [])
        if not isinstance(inventory, list):
            return False, "❗ 인벤토리 데이터가 올바르지 않습니다."

        fishes = [f for f in inventory if isinstance(f, dict) and f.get("rarity") == fish_rarity]
        if not fishes:
            return False, f"❗ {fish_rarity} 등급 물고기가 없습니다!"

        # 물고기 제거 및 경험치 추가
        count = len(fishes)
        user["inventory"] = [f for f in inventory if not (isinstance(f, dict) and f.get("rarity") == fish_rarity)]

        feed_xp = feed_xp_map[fish_rarity]
        total_xp = count * feed_xp
        before_level = pet_equipped.get("level", 1)
        pet_equipped["xp"] = pet_equipped.get("xp", 0) + total_xp

        # 펫 레벨업 체크
        leveled = database.level_up_pet(pet_equipped)

        success_msg = (
            f"🍖 {fish_rarity} 물고기 {count}마리를 먹이로 사용!\n"
            f"→ +{total_xp} 펫 경험치 획득."
        )

        if leveled:
            success_msg += f"\n★ 펫 레벨업! Lv.{before_level} → Lv.{pet_equipped.get('level', 1)}"

        return True, success_msg

    except Exception as e:
        print(f"펫 먹이주기 오류: {e}")
        return False, "❗ 먹이주기 중 오류가 발생했습니다."


def upgrade_pet_stat(user: dict, stat_type: str) -> tuple:
    """펫 스탯 업그레이드 (안전한 접근)"""
    try:
        pet_equipped = user.get("pet_equipped")
        if not pet_equipped or not isinstance(pet_equipped, dict):
            return False, "❗ 펫이 장착되어 있지 않습니다."

        if pet_equipped.get("stat_points", 0) <= 0:
            return False, "❗ 스탯 포인트가 없습니다."

        if stat_type == "agility" and pet_equipped.get("agility", 5) >= 50:
            return False, "❗ 이미 최대 민첩성(50)에 도달했습니다."

        # 스탯 증가
        if stat_type in ["attack", "hp", "agility"]:
            pet_equipped[stat_type] = pet_equipped.get(stat_type, 5) + 1
            pet_equipped["stat_points"] = pet_equipped.get("stat_points", 0) - 1

            stat_names = {"attack": "공격력", "hp": "체력", "agility": "민첩성"}
            success_msg = f"✅ {stat_names[stat_type]} +1 증가! (남은 포인트: {pet_equipped.get('stat_points', 0)})"
            return True, success_msg
        else:
            return False, "❗ 잘못된 스탯 타입입니다."

    except Exception as e:
        print(f"펫 스탯 업그레이드 오류: {e}")
        return False, "❗ 스탯 업그레이드 중 오류가 발생했습니다."


def equip_pet(user: dict, pet_index: int) -> tuple:
    """펫 장착 (안전한 접근)"""
    try:
        pets_owned = user.get("pets_owned", [])
        if not isinstance(pets_owned, list):
            return False, "❗ 펫 데이터가 올바르지 않습니다."

        if pet_index < 0 or pet_index >= len(pets_owned):
            return False, "❗ 잘못된 펫 번호입니다."

        chosen_pet = pets_owned[pet_index]
        if not isinstance(chosen_pet, dict):
            return False, "❗ 펫 데이터가 손상되었습니다."

        user["pet_equipped"] = chosen_pet

        pet_name = chosen_pet.get("name", "이름없음")
        pet_rarity = chosen_pet.get("rarity", "일반")
        success_msg = f"🐾 펫 장착 완료! → [{pet_rarity}] {pet_name}"
        return True, success_msg

    except Exception as e:
        print(f"펫 장착 오류: {e}")
        return False, "❗ 펫 장착 중 오류가 발생했습니다."


def get_pet_combat_info(user: dict, pet: dict) -> str:
    """펫 전투 정보 표시 (안전한 접근)"""
    try:
        if not isinstance(pet, dict):
            return "❗ 펫 정보가 올바르지 않습니다."

        # 안전한 데이터 접근
        pet_rarity = pet.get("rarity", "일반")
        pet_name = pet.get("name", "이름없음")
        pet_level = pet.get("level", 1)

        # 기본 스탯
        base_attack = pet.get("attack", 5)
        base_hp = pet.get("hp", 5)
        base_agility = pet.get("agility", 5)

        # 총 스탯 (장비 + 초신성 보너스 포함)
        total_attack = calculate_pet_total_attack(user, pet)
        total_hp = calculate_pet_total_hp(user, pet)
        total_agility = calculate_pet_total_agility(user, pet)

        # 전투력 계산
        current_attack = total_attack * 200
        current_hp = total_hp * 1000
        current_agility = total_agility * 200
        combat_power = current_attack + current_hp + current_agility

        msg = (
            f"🐲 PVP 전투 정보\n"
            f"펫: [{pet_rarity}] {pet_name} (Lv.{pet_level})\n"
            "━━━━━━━━━━━━━━━━━\n"
            f"📍 공격력: {base_attack} → {total_attack} (실제: {current_attack})\n"
            f"📍 체력: {base_hp} → {total_hp} (실제: {current_hp})\n"
            f"📍 민첩성: {base_agility} → {total_agility} (실제: {current_agility})\n"
            "━━━━━━━━━━━━━━━━━\n"
            f"⚔️ 전투력: {combat_power:,}\n"
        )

        # 장비 정보 표시
        equipment = user.get("pet_equipment", {})
        if isinstance(equipment, dict):
            weapon = equipment.get("weapon")
            armor = equipment.get("armor")
            accessory = equipment.get("accessory")

            if weapon or armor or accessory:
                msg += "━━━━━━━━━━━━━━━━━\n🔧 장착 장비:\n"
                if weapon and isinstance(weapon, dict):
                    msg += f"⚔️ {weapon.get('name', '알 수 없음')} ({weapon.get('rarity', '일반')})\n"
                if armor and isinstance(armor, dict):
                    msg += f"🛡️ {armor.get('name', '알 수 없음')} ({armor.get('rarity', '일반')})\n"
                if accessory and isinstance(accessory, dict):
                    msg += f"💎 {accessory.get('name', '알 수 없음')} ({accessory.get('rarity', '일반')})\n"

                # 세트 효과 확인
                weapon_grade = weapon.get('rarity') if weapon and isinstance(weapon, dict) else None
                armor_grade = armor.get('rarity') if armor and isinstance(armor, dict) else None
                accessory_grade = accessory.get('rarity') if accessory and isinstance(accessory, dict) else None

                if (weapon_grade and armor_grade and accessory_grade and
                    weapon_grade == armor_grade == accessory_grade):
                    msg += f"✨ 세트 효과 활성화! ({weapon_grade} 세트: +10%)\n"

        msg += "━━━━━━━━━━━━━━━━━"
        return msg

    except Exception as e:
        print(f"펫 전투 정보 표시 오류: {e}")
        return "❗ 펫 정보를 불러오는 중 오류가 발생했습니다."


# =============================================================================
# 펫 생성 및 상자 시스템 (안전한 접근)
# =============================================================================

def get_random_pet(rarity: str) -> dict:
    """랜덤 펫 생성 (레전드 등급 지원)"""
    try:
        pet_list = config.pet_names_by_rarity.get(rarity, ["기본펫"])
        name = random.choice(pet_list)

        if rarity == "초신성":
            base_stats = 20
        elif rarity == "레전드":
            base_stats = 25  # 레전드는 더 높은 기본 스탯
        else:
            base_stats = {"일반": 5, "희귀": 7, "전설": 9, "신화": 11, "초월": 13}.get(rarity, 5)

        return {
            "name": name,
            "rarity": rarity,
            "level": 1,
            "xp": 0,
            "stat_points": 0,
            "attack": base_stats,
            "hp": base_stats,
            "agility": base_stats
        }

    except Exception as e:
        print(f"랜덤 펫 생성 오류: {e}")
        return {
            "name": "기본펫",
            "rarity": "일반",
            "level": 1,
            "xp": 0,
            "stat_points": 0,
            "attack": 5,
            "hp": 5,
            "agility": 5
        }


def open_pet_box(user: dict, box_name: str) -> tuple:
    """펫 상자 열기 (안전한 접근)"""
    try:
        if box_name not in config.pet_box_info:
            return False, "❗ 알 수 없는 상자입니다.", {}

        box_info = config.pet_box_info[box_name]
        cost = box_info.get("price", 0)

        if user.get("coin", 0) < cost:
            return False, "❗ 코인이 부족합니다!", {}

        # 등급 결정
        chances = box_info.get("chances", {})
        if not chances:
            return False, "❗ 상자 정보가 올바르지 않습니다.", {}

        rarities = list(chances.keys())
        weights = list(chances.values())
        chosen_rarity = random.choices(rarities, weights=weights, k=1)[0]

        # 초신성 등급은 전체 5명 한정 소유라 주인 없는 이름만 뽑아야 함
        chosen_supernova = None
        if chosen_rarity == "초신성":
            available_supernovas = [name for name, owner in state.supernova_pet_owners.items() if owner is None]
            if not available_supernovas:
                return False, "❗ 현재 소유 가능한 초신성 펫이 없습니다.", {}
            chosen_supernova = random.choice(available_supernovas)

        # 펫 생성
        new_pet = get_random_pet(chosen_rarity)
        if chosen_supernova:
            new_pet["name"] = chosen_supernova

        # 코인 차감 및 펫 추가
        user["coin"] = user.get("coin", 0) - cost

        if "pets_owned" not in user:
            user["pets_owned"] = []
        if not isinstance(user["pets_owned"], list):
            user["pets_owned"] = []

        user["pets_owned"].append(new_pet)

        if chosen_supernova:
            database.update_supernova_owner(chosen_supernova, user["id"])

        success_msg = (
            f"🎁 {box_name} 구매 완료! ({cost:,}골드 소모)\n"
            f"👉 새 펫 획득: [{new_pet['rarity']}] {new_pet['name']} (Lv.{new_pet['level']})"
        )

        return True, success_msg, new_pet

    except Exception as e:
        print(f"펫 상자 열기 오류: {e}")
        return False, "❗ 상자 열기 중 오류가 발생했습니다.", {}
