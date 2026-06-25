#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NAGSI Fishing Bot - 레전드 펫 시스템 (완전 독립형)
fishing9.py에서 import만 하면 모든 기능이 자동으로 추가되는 완전히 독립적인 모듈
"""

import asyncio
import random
import datetime
import sqlite3
import json
import time
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

# =============================================================================
# 레전드 펫 데이터 정의
# =============================================================================

LEGENDARY_PETS = {
    "포세이돈": {
        "name": "포세이돈",
        "rarity": "레전드",
        "attack": 30,
        "hp": 35,
        "agility": 25,
        "level": 1,
        "xp": 0,
        "stat_points": 0,
        "skill": "바다의 분노",
        "skill_description": "1시간 쿨타임, 15분 지속. 그룹에서 낚시 실패 시 강제 성공"
    },
    "하데스": {
        "name": "하데스",
        "rarity": "레전드", 
        "attack": 35,
        "hp": 30,
        "agility": 20,
        "level": 1,
        "xp": 0,
        "stat_points": 0,
        "skill": "저승의 저주",
        "skill_description": "1시간 쿨타임, 5분 지속. 대상자 낚시 금지 (답장으로 사용)"
    },
    "아테나": {
        "name": "아테나",
        "rarity": "레전드",
        "attack": 25,
        "hp": 30,
        "agility": 35,
        "level": 1,
        "xp": 0,
        "stat_points": 0,
        "skill": "전략적 통찰", 
        "skill_description": "1시간 쿨타임, 5분 지속. 낚시 시 초월 50% / 초신성 50% 확정"
    }
}

# 글로벌 데이터
legendary_pet_owners = {}  # {pet_name: user_id}
active_skills = {}  # {skill_type: {chat_id/user_id: {data}}}
skill_cooldowns = {}  # {user_id: {skill_name: last_used_time}}
cursed_users = {}  # {user_id: curse_end_time}

# 모듈 참조용 변수들 (initialize에서 설정됨)
shared_users = None
shared_db_file = None
shared_admins = None
shared_application = None

# =============================================================================
# 데이터베이스 관련 함수
# =============================================================================

def get_db_connection():
    """데이터베이스 연결 (기존 fishing.py와 동일한 방식)"""
    return sqlite3.connect(shared_db_file)

def init_legendary_pet_db():
    """레전드 펫 시스템 데이터베이스 테이블 초기화"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            
            # 기존 테이블들 삭제하고 새로 생성
            c.execute("DROP TABLE IF EXISTS legendary_pet_owners")
            c.execute("DROP TABLE IF EXISTS legendary_skill_logs")
            
            # 레전드 펫 소유권 테이블
            c.execute('''
                CREATE TABLE legendary_pet_owners (
                    pet_name TEXT PRIMARY KEY,
                    owner_id INTEGER NOT NULL,
                    acquired_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            print("  ✓ legendary_pet_owners 테이블 생성 완료")
            
            # 레전드 스킬 사용 로그 테이블
            c.execute('''
                CREATE TABLE legendary_skill_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    pet_name TEXT NOT NULL,
                    skill_name TEXT NOT NULL,
                    target_user_id INTEGER,
                    chat_id INTEGER,
                    used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            print("  ✓ legendary_skill_logs 테이블 생성 완료")
            
            # 인덱스 추가
            c.execute('CREATE INDEX IF NOT EXISTS idx_legendary_owners_pet ON legendary_pet_owners(pet_name)')
            c.execute('CREATE INDEX IF NOT EXISTS idx_legendary_owners_user ON legendary_pet_owners(owner_id)')
            c.execute('CREATE INDEX IF NOT EXISTS idx_legendary_logs_user ON legendary_skill_logs(user_id)')
            c.execute('CREATE INDEX IF NOT EXISTS idx_legendary_logs_chat ON legendary_skill_logs(chat_id)')
            print("  ✓ 레전드 펫 시스템 인덱스 생성 완료")
            
            conn.commit()
            print("✅ 레전드 펫 시스템 데이터베이스 초기화 완료")
            
            # 기존 소유권 정보 로드
            load_legendary_pet_owners()
            
    except Exception as e:
        print(f"❌ 레전드 펫 DB 초기화 오류: {e}")

def load_legendary_pet_owners():
    """데이터베이스에서 레전드 펫 소유권 정보 로드"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("SELECT pet_name, owner_id FROM legendary_pet_owners")
            rows = c.fetchall()
            
            legendary_pet_owners.clear()
            for pet_name, owner_id in rows:
                legendary_pet_owners[pet_name] = owner_id
            
            if legendary_pet_owners:
                print(f"📋 레전드 펫 소유권 정보 로드 완료 ({len(legendary_pet_owners)}개)")
    
    except Exception as e:
        print(f"❌ 레전드 펫 소유권 로드 오류: {e}")

def save_legendary_pet_owner(pet_name, owner_id):
    """레전드 펫 소유권을 데이터베이스에 저장"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute('''
                INSERT OR REPLACE INTO legendary_pet_owners (pet_name, owner_id)
                VALUES (?, ?)
            ''', (pet_name, owner_id))
            conn.commit()
            
            # 메모리에도 업데이트
            legendary_pet_owners[pet_name] = owner_id
            return True
    
    except Exception as e:
        print(f"❌ 레전드 펫 소유권 저장 오류: {e}")
        return False

def remove_legendary_pet_owner(pet_name):
    """레전드 펫 소유권 제거"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("DELETE FROM legendary_pet_owners WHERE pet_name = ?", (pet_name,))
            conn.commit()
            
            # 메모리에서도 제거
            if pet_name in legendary_pet_owners:
                del legendary_pet_owners[pet_name]
            return True
    
    except Exception as e:
        print(f"❌ 레전드 펫 소유권 제거 오류: {e}")
        return False

# =============================================================================
# 스킬 시스템 핵심 로직
# =============================================================================

def can_use_skill(user_id, skill_name):
    """스킬 사용 가능 여부 확인 (쿨타임 체크)"""
    try:
        if user_id not in skill_cooldowns:
            return True, ""
        
        if skill_name not in skill_cooldowns[user_id]:
            return True, ""
        
        last_used = skill_cooldowns[user_id][skill_name]
        current_time = time.time()
        
        # 1시간 쿨타임
        if current_time - last_used < 3600:
            remaining = int(3600 - (current_time - last_used))
            hours = remaining // 3600
            minutes = (remaining % 3600) // 60
            seconds = remaining % 60
            
            if hours > 0:
                time_str = f"{hours}시간 {minutes}분"
            elif minutes > 0:
                time_str = f"{minutes}분 {seconds}초"
            else:
                time_str = f"{seconds}초"
            
            return False, f"⏰ 스킬 쿨타임이 {time_str} 남았습니다."
        
        return True, ""
        
    except Exception as e:
        print(f"스킬 쿨타임 확인 오류: {e}")
        return False, "❗ 스킬 시스템 오류가 발생했습니다."

def use_skill_cooldown(user_id, skill_name):
    """스킬 쿨타임 설정"""
    try:
        if user_id not in skill_cooldowns:
            skill_cooldowns[user_id] = {}
        
        skill_cooldowns[user_id][skill_name] = time.time()
        
    except Exception as e:
        print(f"스킬 쿨타임 설정 오류: {e}")

def log_skill_usage(user_id, pet_name, skill_name, target_user_id=None, chat_id=None):
    """스킬 사용 로그 저장"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute('''
                INSERT INTO legendary_skill_logs (user_id, pet_name, skill_name, target_user_id, chat_id)
                VALUES (?, ?, ?, ?, ?)
            ''', (user_id, pet_name, skill_name, target_user_id, chat_id))
            conn.commit()
            
    except Exception as e:
        print(f"스킬 사용 로그 저장 오류: {e}")

# =============================================================================
# 스킬 활성화 함수들
# =============================================================================

def activate_poseidon_rage(user_id, chat_id):
    """포세이돈 스킬: 바다의 분노 (그룹 버프)"""
    try:
        user = shared_users.get(user_id)
        if not user:
            return False, "❗ 사용자 정보를 찾을 수 없습니다."
        
        # 펫 확인
        pet_equipped = user.get("pet_equipped", {})
        if pet_equipped.get("name") != "포세이돈":
            return False, "❗ 포세이돈을 장착하고 있지 않습니다."
        
        # 쿨타임 체크 (1시간)
        can_use, cooldown_msg = can_use_skill(user_id, "바다의 분노")
        if not can_use:
            return False, cooldown_msg
        
        # 스킬 활성화 (15분간 그룹 버프)
        skill_id = f"poseidon_rage_{chat_id}"
        end_time = time.time() + (15 * 60)  # 15분
        
        active_skills[skill_id] = {
            "type": "poseidon_rage",
            "chat_id": chat_id,
            "caster_id": user_id,
            "end_time": end_time,
            "effect": "fishing_failure_to_success"
        }
        
        # 쿨타임 설정
        use_skill_cooldown(user_id, "바다의 분노")
        
        # 로그 기록
        log_skill_usage(user_id, "포세이돈", "바다의 분노", chat_id=chat_id)
        
        return True, (
            "🌊 <b>바다의 분노!</b>\n"
            "━━━━━━━━━━━━━━━━━\n"
            "🎣 이 그룹에서 15분 동안 낚시 실패 시 바다의 분노로 인해 성공합니다!\n"
            "⏰ 지속시간: 15분\n"
            "❄️ 재사용 대기시간: 1시간"
        )
        
    except Exception as e:
        print(f"포세이돈 스킬 오류: {e}")
        return False, "❗ 스킬 사용 중 오류가 발생했습니다."

def activate_hades_curse(user_id, target_user_id, target_username):
    """하데스 스킬: 저승의 저주 (대상자 낚시 금지)"""
    try:
        user = shared_users.get(user_id)
        if not user:
            return False, "❗ 사용자 정보를 찾을 수 없습니다."
        
        # 펫 확인
        pet_equipped = user.get("pet_equipped", {})
        if pet_equipped.get("name") != "하데스":
            return False, "❗ 하데스를 장착하고 있지 않습니다."
        
        # 쿨타임 체크 (1시간)
        can_use, cooldown_msg = can_use_skill(user_id, "저승의 저주")
        if not can_use:
            return False, cooldown_msg
        
        # 자기 자신에게 사용 금지
        if user_id == target_user_id:
            return False, "❗ 자기 자신에게는 저주를 걸 수 없습니다."
        
        # 저주 적용 (5분간)
        curse_end_time = time.time() + (5 * 60)  # 5분
        cursed_users[target_user_id] = curse_end_time
        
        # 쿨타임 설정
        use_skill_cooldown(user_id, "저승의 저주")
        
        # 로그 기록
        log_skill_usage(user_id, "하데스", "저승의 저주", target_user_id=target_user_id)
        
        return True, (
            "💀 <b>저승의 저주!</b>\n"
            "━━━━━━━━━━━━━━━━━\n"
            f"👤 {target_username}님이 저주에 걸렸습니다!\n"
            "🚫 5분 동안 낚시가 금지됩니다!\n"
            "⏰ 지속시간: 5분\n"
            "❄️ 재사용 대기시간: 1시간"
        )
        
    except Exception as e:
        print(f"하데스 스킬 오류: {e}")
        return False, "❗ 스킬 사용 중 오류가 발생했습니다."

def activate_athena_insight(user_id):
    """아테나 스킬: 전략적 통찰 (개인 버프)"""
    try:
        user = shared_users.get(user_id)
        if not user:
            return False, "❗ 사용자 정보를 찾을 수 없습니다."
        
        # 펫 확인
        pet_equipped = user.get("pet_equipped", {})
        if pet_equipped.get("name") != "아테나":
            return False, "❗ 아테나를 장착하고 있지 않습니다."
        
        # 쿨타임 체크 (1시간)
        can_use, cooldown_msg = can_use_skill(user_id, "전략적 통찰")
        if not can_use:
            return False, cooldown_msg
        
        # 스킬 활성화 (5분간 개인 버프)
        skill_id = f"athena_insight_{user_id}"
        end_time = time.time() + (5 * 60)  # 5분
        
        active_skills[skill_id] = {
            "type": "athena_insight",
            "user_id": user_id,
            "end_time": end_time,
            "effect": "force_rare_fish"  # 초월 50%, 초신성 50%
        }
        
        # 쿨타임 설정
        use_skill_cooldown(user_id, "전략적 통찰")
        
        # 로그 기록
        log_skill_usage(user_id, "아테나", "전략적 통찰")
        
        return True, (
            "🛡️ <b>전략적 통찰!</b>\n"
            "━━━━━━━━━━━━━━━━━\n"
            "🎯 5분 동안 낚시 시 초월(50%) 또는 초신성(50%) 물고기만 잡힙니다!\n"
            "⏰ 지속시간: 5분\n"
            "❄️ 재사용 대기시간: 1시간"
        )
        
    except Exception as e:
        print(f"아테나 스킬 오류: {e}")
        return False, "❗ 스킬 사용 중 오류가 발생했습니다."

# =============================================================================
# 스킬 확인 함수들
# =============================================================================

def is_poseidon_rage_active(chat_id):
    """포세이돈 바다의 분노가 활성화되어 있는지 확인"""
    skill_id = f"poseidon_rage_{chat_id}"
    if skill_id in active_skills:
        if time.time() < active_skills[skill_id]["end_time"]:
            return True
        else:
            # 만료된 스킬 제거
            del active_skills[skill_id]
    return False

def is_user_cursed(user_id):
    """사용자가 하데스 저주에 걸려있는지 확인"""
    if user_id in cursed_users:
        if time.time() < cursed_users[user_id]:
            return True
        else:
            # 만료된 저주 제거
            del cursed_users[user_id]
    return False

def is_athena_insight_active(user_id):
    """아테나 전략적 통찰이 활성화되어 있는지 확인"""
    skill_id = f"athena_insight_{user_id}"
    if skill_id in active_skills:
        if time.time() < active_skills[skill_id]["end_time"]:
            return True
        else:
            # 만료된 스킬 제거
            del active_skills[skill_id]
    return False

def apply_athena_insight_fishing(user_id):
    """아테나 통찰 적용 - 초월/초신성만 나오게"""
    if is_athena_insight_active(user_id):
        # 50% 확률로 초월 또는 초신성
        return random.choice(["초월", "초신성"])
    return None

# =============================================================================
# 낚시 훅 함수
# =============================================================================

def fishing_hook(user_id, chat_id, fishing_params):
    """낚시 시 레전드 펫 스킬 효과 적용"""
    try:
        # 1. 하데스 저주 확인 (낚시 금지)
        if is_user_cursed(user_id):
            return {
                "blocked": True,
                "message": "💀 저승의 저주로 인하여 낚시가 금지되었습니다."
            }
        
        # 2. 포세이돈 바다의 분노 확인 (실패 -> 성공)
        if fishing_params.get("failed") and is_poseidon_rage_active(chat_id):
            return {
                "force_success": True,
                "message": "🌊 바다의 분노로 인해 낚시가 성공했습니다!"
            }
        
# 3. 아테나 전략적 통찰 확인 (물고기 등급 강제 변경)
        # 🔥 수정: 성공한 낚시에만 적용 (실패 시에는 적용 안됨)
        if not fishing_params.get("failed"):  # 실패하지 않은 경우에만
            forced_rarity = apply_athena_insight_fishing(user_id)
            if forced_rarity:
                return {
                    "force_rarity": forced_rarity,
                    "message": "🛡️ 전략적 통찰로 인해 고급 물고기를 발견했습니다!"
                }        

        # 스킬 효과 없음
        return {"no_effect": True}
        
    except Exception as e:
        print(f"낚시 훅 오류: {e}")
        return {"no_effect": True}

# =============================================================================
# 명령어 핸들러들
# =============================================================================

async def skill_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/스킬 명령어 - 모든 레전드 펫 스킬 지원"""
    try:
        user_id = update.effective_user.id
        chat_id = update.effective_chat.id
        
        user = shared_users.get(user_id)
        if not user:
            await update.message.reply_text("❗ 사용자 정보를 찾을 수 없습니다.")
            return
        
        # 펫 장착 확인
        pet_equipped = user.get("pet_equipped", {})
        if not pet_equipped:
            await update.message.reply_text("❗ 펫을 먼저 장착해주세요.")
            return
        
        pet_name = pet_equipped.get("name", "")
        pet_rarity = pet_equipped.get("rarity", "")
        
        # 레전드 펫만 스킬 사용 가능
        if pet_rarity != "레전드":
            await update.message.reply_text(
                f"❗ {pet_name}은(는) 스킬을 사용할 수 없습니다.\n"
                "스킬 사용 가능한 펫: 포세이돈, 하데스, 아테나"
            )
            return
        
        # 펫별 스킬 처리
        if pet_name == "포세이돈":
            success, message = activate_poseidon_rage(user_id, chat_id)
            await update.message.reply_text(message, parse_mode="HTML")
            
        elif pet_name == "하데스":
            # 답장 메시지 확인
            replied_message = update.message.reply_to_message
            if not replied_message:
                await update.message.reply_text("❗ 저주를 걸 대상의 메시지에 답장으로 사용하세요.")
                return
            
            target_user_id = replied_message.from_user.id
            target_username = replied_message.from_user.first_name or "Unknown"
            
            success, message = activate_hades_curse(user_id, target_user_id, target_username)
            await update.message.reply_text(message, parse_mode="HTML")
            
        elif pet_name == "아테나":
            success, message = activate_athena_insight(user_id)
            await update.message.reply_text(message, parse_mode="HTML")
            
        else:
            await update.message.reply_text(
                f"❗ {pet_name}은(는) 알 수 없는 레전드 펫입니다."
            )
        
    except Exception as e:
        print(f"스킬 명령어 오류: {e}")
        await update.message.reply_text("❗ 스킬 사용 중 오류가 발생했습니다.")

async def legendary_pet_info_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/레전드펫정보 명령어 - 레전드 펫 정보 표시"""
    try:
        lines = ["🐲 <b>레전드 펫 정보</b>", "━━━━━━━━━━━━━━━━━━━━━━━━━"]
        
        for pet_name, pet_data in LEGENDARY_PETS.items():
            owner_id = legendary_pet_owners.get(pet_name)
            
            if owner_id and owner_id in shared_users:
                owner_name = shared_users[owner_id].get("tag", "Unknown")
                owner_status = f"소유자: {owner_name}"
            else:
                owner_status = "소유자: 없음"
            
            lines.extend([
                f"\n🏷️ <b>{pet_name}</b>",
                f"⚔️ 공격력: {pet_data['attack']}",
                f"❤️ 체력: {pet_data['hp']}", 
                f"⚡ 민첩성: {pet_data['agility']}",
                f"🌟 스킬: {pet_data['skill']}",
                f"📝 설명: {pet_data['skill_description']}",
                f"👤 {owner_status}"
            ])
        
        lines.append(f"\n📊 총 {len(LEGENDARY_PETS)}종의 레전드 펫이 있습니다.")
        
        text = "\n".join(lines)
        await update.message.reply_text(text, parse_mode="HTML")
        
    except Exception as e:
        print(f"레전드 펫 정보 명령어 오류: {e}")
        await update.message.reply_text("❗ 명령어 처리 중 오류가 발생했습니다.")

async def give_legendary_pet_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/레전드펫지급 [펫이름] - 관리자 전용"""
    try:
        # 관리자 확인
        if update.effective_user.id not in shared_admins:
            await update.message.reply_text("⛔ 권한이 없습니다.")
            return
        
        # 답장 메시지 확인
        replied_message = update.message.reply_to_message
        if not replied_message:
            await update.message.reply_text("⚠️ 대상 사용자의 메시지에 답장으로 사용하세요.")
            return
        
        # 명령어 파싱
        args = update.message.text.split()
        if len(args) < 2:
            await update.message.reply_text("❗ 사용법: /레전드펫지급 [펫이름]\n예: /레전드펫지급 포세이돈")
            return
        
        pet_name = args[1]
        target_user_id = replied_message.from_user.id
        target_user = shared_users.get(target_user_id)
        
        if not target_user:
            await update.message.reply_text("❗ 대상 사용자 정보를 찾을 수 없습니다.")
            return
        
        # 펫 지급
        success, message = give_legendary_pet_to_user(target_user, pet_name, update.effective_user.id)
        await update.message.reply_text(message)
        
        if success:
            # 대상 사용자에게도 알림
            try:
                await context.bot.send_message(
                    chat_id=target_user_id,
                    text=f"🎉 관리자로부터 레전드 펫 '{pet_name}'을(를) 받았습니다!\n/펫 명령어로 확인해보세요."
                )
            except:
                pass  # DM 전송 실패해도 무시
        
    except Exception as e:
        print(f"레전드 펫 지급 명령어 오류: {e}")
        await update.message.reply_text("❗ 명령어 처리 중 오류가 발생했습니다.")

# =============================================================================
# 펫 지급 시스템 확장 (기존 시스템에 연동)
# =============================================================================

def give_legendary_pet_to_user(user, pet_name, admin_id):
    """사용자에게 레전드 펫 지급 (기존 펫 지급 시스템 확장)"""
    try:
        # 레전드 펫 존재 여부 확인
        if pet_name not in LEGENDARY_PETS:
            return False, f"❗ '{pet_name}' 레전드 펫이 존재하지 않습니다."
        
        # 이미 소유자가 있는지 확인
        if pet_name in legendary_pet_owners:
            current_owner_id = legendary_pet_owners[pet_name]
            if current_owner_id in shared_users:
                current_owner_name = shared_users[current_owner_id].get("tag", "Unknown")
                return False, f"❗ '{pet_name}' 펫은 이미 {current_owner_name}님이 소유하고 있습니다."
        
        # 레전드 펫 데이터 생성
        legendary_pet = LEGENDARY_PETS[pet_name].copy()
        
        # 사용자 펫 목록에 추가
        if "pets_owned" not in user:
            user["pets_owned"] = []
        user["pets_owned"].append(legendary_pet)
        
        # 소유권 등록
        save_legendary_pet_owner(pet_name, user["id"])
        
        return True, f"✅ 레전드 펫 '{pet_name}' 지급 완료!"
        
    except Exception as e:
        print(f"레전드 펫 지급 오류: {e}")
        return False, "❗ 레전드 펫 지급 중 오류가 발생했습니다."

# =============================================================================
# 정리 작업
# =============================================================================

def cleanup_expired_skills(context: ContextTypes.DEFAULT_TYPE):
    """만료된 스킬과 저주 정리"""
    try:
        current_time = time.time()
        cleaned_count = 0
        
        # 만료된 활성 스킬 제거
        expired_skills = []
        for skill_id, skill_data in active_skills.items():
            if current_time > skill_data["end_time"]:
                expired_skills.append(skill_id)
        
        for skill_id in expired_skills:
            del active_skills[skill_id]
            cleaned_count += 1
        
        # 만료된 저주 제거
        expired_cursed = []
        for user_id, curse_end_time in cursed_users.items():
            if current_time > curse_end_time:
                expired_cursed.append(user_id)
        
        for user_id in expired_cursed:
            del cursed_users[user_id]
            cleaned_count += 1
        
        if cleaned_count > 0:
            print(f"🧹 만료된 레전드 펫 스킬 효과 {cleaned_count}개 정리 완료")
        
    except Exception as e:
        print(f"❌ 레전드 펫 스킬 정리 오류: {e}")

# =============================================================================
# 핸들러 등록 및 초기화
# =============================================================================

def register_legendary_pet_handlers(application):
    """레전드 펫 시스템 핸들러 등록"""
    try:
        # 명령어 핸들러들
        application.add_handler(MessageHandler(
            filters.Regex(r"^/스킬$"),
            skill_command
        ), group=1)
        
        application.add_handler(MessageHandler(
            filters.Regex(r"^/레전드펫정보$"),
            legendary_pet_info_command
        ), group=1)
        
        # 관리자 명령어
        application.add_handler(MessageHandler(
            filters.Regex(r"^/레전드펫지급\s+(.+)$"),
            give_legendary_pet_command
        ), group=1)
        
        print("✅ 레전드 펫 시스템 핸들러 등록 완료")
    
    except Exception as e:
        print(f"❌ 레전드 펫 핸들러 등록 오류: {e}")

def setup_legendary_pet_jobs(application):
    """레전드 펫 관련 주기적 작업 설정"""
    try:
        job_queue = application.job_queue
        
        # 10분마다 만료된 스킬 효과 정리
        job_queue.run_repeating(
            cleanup_expired_skills,
            interval=600,  # 10분
            first=60,      # 봇 시작 1분 후부터
            name="legendary_skill_cleanup"
        )
        
        print("✅ 레전드 펫 주기적 작업 설정 완료")
    
    except Exception as e:
        print(f"❌ 레전드 펫 주기적 작업 설정 오류: {e}")

def initialize(users, db_file, admins, application):
    """레전드 펫 시스템 초기화 함수 (fishing9.py에서 호출)"""
    global shared_users, shared_db_file, shared_admins, shared_application
    
    try:
        # 공유 변수 설정
        shared_users = users
        shared_db_file = db_file
        shared_admins = admins
        shared_application = application
        
        # 데이터베이스 초기화
        init_legendary_pet_db()
        
        # 핸들러 등록
        register_legendary_pet_handlers(application)
        
        # 주기적 작업 설정
        setup_legendary_pet_jobs(application)
        
        print("🐲 레전드 펫 시스템 초기화 완료")
        
        # 외부에서 사용할 함수들 반환
        return {
            "fishing_hook": fishing_hook,  # 낚시 시 호출할 함수
            "give_legendary_pet": give_legendary_pet_to_user,  # 펫 지급 함수
            "get_legendary_owners": lambda: legendary_pet_owners.copy(),  # 소유자 목록
            "is_poseidon_rage_active": is_poseidon_rage_active,  # 포세이돈 스킬 확인
            "is_user_cursed": is_user_cursed,  # 하데스 저주 확인
            "is_athena_insight_active": is_athena_insight_active,  # 아테나 스킬 확인
            "give_legendary_pet_command": give_legendary_pet_command  # 관리자 명령어
        }
    
    except Exception as e:
        print(f"❌ 레전드 펫 시스템 초기화 오류: {e}")
        return None

# =============================================================================
# 모듈 진입점
# =============================================================================

if __name__ == "__main__":
    print("🐲 NAGSI 레전드 펫 시스템")
    print("이 모듈은 fishing9.py에서 import되어 사용됩니다.")
    print("직접 실행하지 마세요!")
