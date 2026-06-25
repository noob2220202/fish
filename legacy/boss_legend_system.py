# -*- coding: utf-8 -*-
"""
보스 시스템 및 레전드 펫 모듈
fishing6.py에서 import해서 사용
"""

import random
import datetime
import json
import sqlite3
from contextlib import contextmanager
from typing import Dict, Optional, List, Tuple, Any

# =============================================================================
# 전역 변수
# =============================================================================

# 보스 시스템 관련
field_bosses = {}  # 필드보스 {chat_id: boss_data}
world_boss = None  # 월드보스 데이터
boss_cooldowns = {}  # 보스 공격 쿨다운 {user_id: {boss_id: last_attack_time}}
boss_templates = {}  # 보스 템플릿 {name: {hp, debuff, gold}}
group_debuffs = {}  # 그룹 디버프 {chat_id: {type, end_time, rate}}
boss_damage_log = {}  # 보스 데미지 로그 {boss_id: {user_id: total_damage}}

# 레전드 펫 소유자 추적 (1명 제한)
legend_pet_owners = {
    "포세이돈": None
}

# 레전드 펫 능력 정의
LEGEND_PET_ABILITIES = {
    "포세이돈": {
        "fish_sell_multiplier": 2.0,
        "fishing_success_rate": 100,
        "combat_attack_multiplier": 2.0,
        "combat_hp_multiplier": 2.0,
        "skill_cooldown": 10,  # 24시간
        "skill_duration": 30 * 60,    # 30분
        "description": "물고기 판매가격 2배, 상시 낚시 성공률 100%, 전투시 공격력/체력 2배, 전용 스킬 사용 가능"
    }
}

# =============================================================================
# 데이터베이스 관리
# =============================================================================

@contextmanager
def get_db_connection(db_file: str):
    """데이터베이스 연결 (메인 모듈에서 DB_FILE 전달받음)"""
    conn = None
    try:
        conn = sqlite3.connect(db_file, check_same_thread=False)
        conn.execute("PRAGMA encoding = 'UTF-8'")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.row_factory = sqlite3.Row
        conn.isolation_level = None
        yield conn
    except sqlite3.Error as e:
        if conn:
            conn.rollback()
        print(f"보스 시스템 DB 오류: {e}")
        raise
    finally:
        if conn:
            conn.close()

def init_boss_tables(db_file: str):
    """보스 시스템 테이블 초기화"""
    try:
        with get_db_connection(db_file) as conn:
            c = conn.cursor()
            c.execute("BEGIN")
            
            # 기존 테이블 확인
            c.execute("SELECT name FROM sqlite_master WHERE type='table'")
            existing_tables = [row[0] for row in c.fetchall()]
            
            # 필드보스 테이블
            if 'field_bosses' not in existing_tables:
                c.execute('''
                    CREATE TABLE field_bosses (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        chat_id INTEGER NOT NULL,
                        name TEXT NOT NULL,
                        max_hp INTEGER NOT NULL,
                        current_hp INTEGER NOT NULL,
                        debuff_rate INTEGER NOT NULL,
                        gold_reward INTEGER NOT NULL,
                        spawn_time TIMESTAMP NOT NULL,
                        participants TEXT DEFAULT '[]',
                        status TEXT DEFAULT 'active'
                    )
                ''')
                c.execute('CREATE INDEX idx_field_boss_chat ON field_bosses(chat_id)')
                print("✅ field_bosses 테이블 생성 완료")
            
            # 월드보스 테이블
            if 'world_bosses' not in existing_tables:
                c.execute('''
                    CREATE TABLE world_bosses (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT NOT NULL,
                        max_hp INTEGER NOT NULL,
                        current_hp INTEGER NOT NULL,
                        debuff_rate INTEGER NOT NULL,
                        gold_reward INTEGER NOT NULL,
                        spawn_time TIMESTAMP NOT NULL,
                        participants TEXT DEFAULT '[]',
                        status TEXT DEFAULT 'active'
                    )
                ''')
                print("✅ world_bosses 테이블 생성 완료")
            
            # 보스 템플릿 테이블
            if 'boss_templates' not in existing_tables:
                c.execute('''
                    CREATE TABLE boss_templates (
                        name TEXT PRIMARY KEY,
                        hp INTEGER NOT NULL,
                        debuff_rate INTEGER NOT NULL,
                        gold_reward INTEGER NOT NULL,
                        created_by INTEGER NOT NULL,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                ''')
                print("✅ boss_templates 테이블 생성 완료")
            
            # 그룹 디버프 테이블
            if 'group_debuffs' not in existing_tables:
                c.execute('''
                    CREATE TABLE group_debuffs (
                        chat_id INTEGER PRIMARY KEY,
                        debuff_type TEXT NOT NULL,
                        debuff_rate INTEGER NOT NULL,
                        end_time TIMESTAMP NOT NULL,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                ''')
                print("✅ group_debuffs 테이블 생성 완료")
            
            # 레전드 펫 소유자 테이블
            if 'legend_owners' not in existing_tables:
                c.execute('''
                    CREATE TABLE legend_owners (
                        pet_name TEXT PRIMARY KEY,
                        owner_id INTEGER,
                        acquired_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                ''')
                # 포세이돈 초기 데이터 삽입
                c.execute("INSERT OR IGNORE INTO legend_owners (pet_name, owner_id) VALUES (?, ?)", ("포세이돈", None))
                print("✅ legend_owners 테이블 생성 완료")
            
            c.execute("COMMIT")
            print("✅ 보스 시스템 및 레전드 펫 DB 초기화 완료")
            
    except Exception as e:
        print(f"❌ 보스 시스템 DB 초기화 오류: {e}")

def load_data(db_file: str):
    """데이터 로드"""
    global field_bosses, world_boss, boss_templates, group_debuffs, legend_pet_owners
    
    try:
        with get_db_connection(db_file) as conn:
            c = conn.cursor()
            
            # 보스 템플릿 로드
            c.execute("SELECT name, hp, debuff_rate, gold_reward FROM boss_templates")
            for row in c.fetchall():
                boss_templates[row[0]] = {
                    "hp": row[1],
                    "debuff": row[2], 
                    "gold": row[3]
                }
            
            # 레전드 펫 소유자 로드
            c.execute("SELECT pet_name, owner_id FROM legend_owners")
            for row in c.fetchall():
                legend_pet_owners[row[0]] = row[1]
            
            # 활성 필드보스 로드
            c.execute("""
                SELECT id, chat_id, name, max_hp, current_hp, debuff_rate, gold_reward, 
                       spawn_time, participants, status 
                FROM field_bosses WHERE status = 'active'
            """)
            for row in c.fetchall():
                participants = json.loads(row[8]) if row[8] else []
                field_bosses[row[1]] = {
                    "id": row[0],
                    "name": row[2],
                    "max_hp": row[3],
                    "current_hp": row[4],
                    "debuff_rate": row[5],
                    "gold_reward": row[6],
                    "spawn_time": row[7],
                    "participants": participants,
                    "status": row[9]
                }
            
            # 활성 월드보스 로드
            c.execute("""
                SELECT id, name, max_hp, current_hp, debuff_rate, gold_reward, 
                       spawn_time, participants, status 
                FROM world_bosses WHERE status = 'active' ORDER BY id DESC LIMIT 1
            """)
            row = c.fetchone()
            if row:
                participants = json.loads(row[7]) if row[7] else []
                world_boss = {
                    "id": row[0],
                    "name": row[1],
                    "max_hp": row[2],
                    "current_hp": row[3],
                    "debuff_rate": row[4],
                    "gold_reward": row[5],
                    "spawn_time": row[6],
                    "participants": participants,
                    "status": row[8]
                }
            
            # 활성 그룹 디버프 로드
            now = datetime.datetime.now()
            c.execute("""
                SELECT chat_id, debuff_type, debuff_rate, end_time 
                FROM group_debuffs WHERE end_time > ?
            """, (now.isoformat(),))
            for row in c.fetchall():
                group_debuffs[row[0]] = {
                    "type": row[1],
                    "rate": row[2],
                    "end_time": row[3]
                }
            
            print(f"✅ 보스 데이터 로드 완료: 템플릿 {len(boss_templates)}개, 필드보스 {len(field_bosses)}개")
            
    except Exception as e:
        print(f"❌ 보스 데이터 로드 오류: {e}")

# =============================================================================
# 보스 시스템 유틸리티 함수들
# =============================================================================

def create_hp_bar(current_hp: int, max_hp: int, bar_length: int = 20) -> str:
    """체력바 생성"""
    if max_hp <= 0:
        return "▱" * bar_length
    
    percentage = current_hp / max_hp
    filled_length = int(bar_length * percentage)
    
    bar = "▰" * filled_length + "▱" * (bar_length - filled_length)
    return f"{bar} {current_hp:,}/{max_hp:,} HP"

def check_boss_spawn() -> bool:
    """보스 출현 확률 체크 (0.01%)"""
    return random.random() < 0.0001

def check_group_debuff(chat_id: int, db_file: str) -> dict:
    """그룹 디버프 확인"""
    if chat_id not in group_debuffs:
        return {"active": False}
    
    debuff = group_debuffs[chat_id]
    now = datetime.datetime.now()
    end_time = datetime.datetime.fromisoformat(debuff["end_time"])
    
    if now >= end_time:
        # 디버프 만료
        del group_debuffs[chat_id]
        
        # DB에서도 삭제
        try:
            with get_db_connection(db_file) as conn:
                c = conn.cursor()
                c.execute("DELETE FROM group_debuffs WHERE chat_id = ?", (chat_id,))
                conn.commit()
        except Exception as e:
            print(f"디버프 삭제 오류: {e}")
        
        return {"active": False}
    
    return {
        "active": True,
        "type": debuff["type"],
        "rate": debuff["rate"],
        "end_time": debuff["end_time"]
    }

def apply_group_debuff(chat_id: int, debuff_type: str, debuff_rate: int, duration_hours: int, db_file: str):
    """그룹 디버프 적용"""
    end_time = datetime.datetime.now() + datetime.timedelta(hours=duration_hours)
    
    group_debuffs[chat_id] = {
        "type": debuff_type,
        "rate": debuff_rate,
        "end_time": end_time.isoformat()
    }
    
    # DB에 저장
    try:
        with get_db_connection(db_file) as conn:
            c = conn.cursor()
            c.execute("""
                INSERT OR REPLACE INTO group_debuffs 
                (chat_id, debuff_type, debuff_rate, end_time) 
                VALUES (?, ?, ?, ?)
            """, (chat_id, debuff_type, debuff_rate, end_time.isoformat()))
            conn.commit()
    except Exception as e:
        print(f"디버프 저장 오류: {e}")

def spawn_field_boss(chat_id: int, name: str, db_file: str) -> bool:
    """필드보스 스폰"""
    if name not in boss_templates:
        return False
    
    template = boss_templates[name]
    now = datetime.datetime.now()
    
    boss_data = {
        "name": name,
        "max_hp": template["hp"],
        "current_hp": template["hp"],
        "debuff_rate": template["debuff"],
        "gold_reward": template["gold"],
        "spawn_time": now.isoformat(),
        "participants": [],
        "status": "active"
    }
    
    try:
        with get_db_connection(db_file) as conn:
            c = conn.cursor()
            c.execute("""
                INSERT INTO field_bosses 
                (chat_id, name, max_hp, current_hp, debuff_rate, gold_reward, spawn_time, participants, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (chat_id, name, template["hp"], template["hp"], template["debuff"], 
                  template["gold"], now.isoformat(), "[]", "active"))
            
            boss_id = c.lastrowid
            boss_data["id"] = boss_id
            field_bosses[chat_id] = boss_data
            conn.commit()
            return True
    except Exception as e:
        print(f"필드보스 스폰 오류: {e}")
        return False

def spawn_world_boss(name: str, hp: int, debuff_rate: int, gold_reward: int, db_file: str) -> bool:
    """월드보스 스폰"""
    global world_boss
    
    now = datetime.datetime.now()
    
    boss_data = {
        "name": name,
        "max_hp": hp,
        "current_hp": hp,
        "debuff_rate": debuff_rate,
        "gold_reward": gold_reward,
        "spawn_time": now.isoformat(),
        "participants": [],
        "status": "active"
    }
    
    try:
        with get_db_connection(db_file) as conn:
            c = conn.cursor()
            c.execute("""
                INSERT INTO world_bosses 
                (name, max_hp, current_hp, debuff_rate, gold_reward, spawn_time, participants, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (name, hp, hp, debuff_rate, gold_reward, now.isoformat(), "[]", "active"))
            
            boss_id = c.lastrowid
            boss_data["id"] = boss_id
            world_boss = boss_data
            conn.commit()
            return True
    except Exception as e:
        print(f"월드보스 스폰 오류: {e}")
        return False

def attack_boss(user_id: int, user_attack: int, boss_type: str, boss_id: int, db_file: str) -> dict:
    """보스 공격"""
    try:
        if boss_type == "field":
            boss = None
            for chat_id, boss_data in field_bosses.items():
                if boss_data.get("id") == boss_id:
                    boss = boss_data
                    break
        else:  # world
            boss = world_boss
            
        if not boss or boss.get("status") != "active":
            return {"success": False, "message": "보스를 찾을 수 없거나 이미 처치되었습니다."}
        
        # 참여자 확인
        if user_id in boss["participants"]:
            return {"success": False, "message": "이미 이 보스를 공격했습니다."}
        
        # 데미지 적용
        boss["current_hp"] = max(0, boss["current_hp"] - user_attack)
        boss["participants"].append(user_id)
        
        # DB 업데이트
        table = "field_bosses" if boss_type == "field" else "world_bosses"
        with get_db_connection(db_file) as conn:
            c = conn.cursor()
            c.execute(f"""
                UPDATE {table} 
                SET current_hp = ?, participants = ? 
                WHERE id = ?
            """, (boss["current_hp"], json.dumps(boss["participants"]), boss["id"]))
            conn.commit()
        
        # 보스 처치 확인
        if boss["current_hp"] <= 0:
            # 보스 처치 완료
            boss["status"] = "defeated"
            
            # 보상 지급 (참여자들에게 균등 분배)
            reward_per_user = boss["gold_reward"] // len(boss["participants"])
            
            # 그룹 버프 적용 (2시간)
            if boss_type == "field":
                for chat_id, boss_data in field_bosses.items():
                    if boss_data.get("id") == boss_id:
                        apply_group_debuff(chat_id, "boss_victory", 100, 2, db_file)
                        del field_bosses[chat_id]
                        break
            else:
                # 월드보스 처치시 모든 그룹에 버프 (구현 필요시)
                pass
            
            return {
                "success": True,
                "defeated": True,
                "message": f"🎉 보스 처치 완료!\n💰 보상: {reward_per_user:,}골드\n✨ 2시간 동안 낚시 성공률 100%!",
                "reward": reward_per_user,
                "participants": boss["participants"]
            }
        else:
            return {
                "success": True,
                "defeated": False,
                "message": f"⚔️ {user_attack:,} 데미지!\n💖 남은 체력: {boss['current_hp']:,}/{boss['max_hp']:,}",
                "remaining_hp": boss["current_hp"],
                "max_hp": boss["max_hp"]
            }
            
    except Exception as e:
        print(f"보스 공격 오류: {e}")
        return {"success": False, "message": "보스 공격 중 오류가 발생했습니다."}

# =============================================================================
# 레전드 펫 관리 함수들
# =============================================================================

def check_legend_pet_availability(pet_name: str) -> bool:
    """레전드 펫 소유 가능 여부 확인"""
    return legend_pet_owners.get(pet_name) is None

def update_legend_pet_owner(pet_name: str, owner_id: int, db_file: str) -> bool:
    """레전드 펫 소유권 업데이트"""
    try:
        with get_db_connection(db_file) as conn:
            c = conn.cursor()
            c.execute("""
                UPDATE legend_owners 
                SET owner_id = ?, acquired_at = CURRENT_TIMESTAMP 
                WHERE pet_name = ?
            """, (owner_id, pet_name))
            conn.commit()
            
            # 메모리 업데이트
            legend_pet_owners[pet_name] = owner_id
            return True
            
    except Exception as e:
        print(f"레전드 펫 소유권 업데이트 오류: {e}")
        return False

def get_legend_pet_abilities(pet_name: str) -> dict:
    """레전드 펫 능력 반환"""
    return LEGEND_PET_ABILITIES.get(pet_name, {})

def check_poseidon_skill_available(user_data: dict) -> tuple:
    """포세이돈 스킬 사용 가능 여부 확인"""
    pet_equipped = user_data.get("pet_equipped")
    if not pet_equipped or not isinstance(pet_equipped, dict):
        return False, "레전드 펫이 장착되어 있지 않습니다."
    
    if (pet_equipped.get("rarity") != "레전드" or 
        pet_equipped.get("name") != "포세이돈"):
        return False, "포세이돈 펫이 장착되어 있지 않습니다."
    
    # 쿨다운 확인 (24시간)
    last_skill_use = user_data.get("poseidon_last_skill")
    if last_skill_use:
        try:
            last_time = datetime.datetime.fromisoformat(last_skill_use)
            elapsed = (datetime.datetime.now() - last_time).total_seconds()
            cooldown_remaining = 24 * 3600 - elapsed
            if cooldown_remaining > 0:
                hours = int(cooldown_remaining // 3600)
                minutes = int((cooldown_remaining % 3600) // 60)
                return False, f"쿨다운 중입니다. 남은 시간: {hours}시간 {minutes}분"
        except:
            pass
    
    return True, "사용 가능"

def use_poseidon_skill(user_data: dict, chat_id: int, db_file: str) -> dict:
    """포세이돈 스킬 사용"""
    available, message = check_poseidon_skill_available(user_data)
    if not available:
        return {"success": False, "message": message}
    
    now = datetime.datetime.now()
    end_time = now + datetime.timedelta(minutes=30)  # 30분 지속
    
    # 그룹 버프 적용 (낚시 성공률 100%)
    apply_group_debuff(chat_id, "poseidon_skill", 100, 0.5, db_file)  # 30분 = 0.5시간
    
    # 쿨다운 설정
    user_data["poseidon_last_skill"] = now.isoformat()
    
    return {
        "success": True, 
        "message": (
            "🔱 <b>포세이돈의 축복</b>\n"
            "━━━━━━━━━━━━━━━━━\n"
            "✨ 이 그룹의 낚시 성공률이 30분간 100%가 됩니다!\n"
            "⚔️ 필드보스에 대한 데미지가 2배가 됩니다!\n"
            "⏰ 다음 사용까지: 24시간"
        )
    }

# =============================================================================
# 펫 능력 적용 함수들
# =============================================================================

def apply_legend_pet_fishing_bonus(user_data: dict, base_success_rate: int) -> int:
    """레전드 펫 낚시 보너스 적용"""
    pet_equipped = user_data.get("pet_equipped")
    if not pet_equipped or pet_equipped.get("rarity") != "레전드":
        return base_success_rate
    
    pet_name = pet_equipped.get("name")
    abilities = get_legend_pet_abilities(pet_name)
    
    if "fishing_success_rate" in abilities:
        return abilities["fishing_success_rate"]  # 포세이돈: 100%
    
    return base_success_rate

def apply_legend_pet_sell_bonus(user_data: dict, base_price: int) -> int:
    """레전드 펫 판매 보너스 적용"""
    pet_equipped = user_data.get("pet_equipped")
    if not pet_equipped or pet_equipped.get("rarity") != "레전드":
        return base_price
    
    pet_name = pet_equipped.get("name")
    abilities = get_legend_pet_abilities(pet_name)
    
    if "fish_sell_multiplier" in abilities:
        return int(base_price * abilities["fish_sell_multiplier"])  # 포세이돈: 2배
    
    return base_price

def apply_legend_pet_combat_bonus(user_data: dict, base_attack: int, base_hp: int) -> tuple:
    """레전드 펫 전투 보너스 적용"""
    pet_equipped = user_data.get("pet_equipped")
    if not pet_equipped or pet_equipped.get("rarity") != "레전드":
        return base_attack, base_hp
    
    pet_name = pet_equipped.get("name")
    abilities = get_legend_pet_abilities(pet_name)
    
    attack_multiplier = abilities.get("combat_attack_multiplier", 1.0)
    hp_multiplier = abilities.get("combat_hp_multiplier", 1.0)
    
    return int(base_attack * attack_multiplier), int(base_hp * hp_multiplier)

# =============================================================================
# 보스 템플릿 관리 함수들
# =============================================================================

def add_boss_template(name: str, hp: int, debuff_rate: int, gold_reward: int, created_by: int, db_file: str) -> bool:
    """보스 템플릿 추가"""
    try:
        boss_templates[name] = {
            "hp": hp,
            "debuff": debuff_rate,
            "gold": gold_reward
        }
        
        with get_db_connection(db_file) as conn:
            c = conn.cursor()
            c.execute("""
                INSERT OR REPLACE INTO boss_templates 
                (name, hp, debuff_rate, gold_reward, created_by) 
                VALUES (?, ?, ?, ?, ?)
            """, (name, hp, debuff_rate, gold_reward, created_by))
            conn.commit()
            return True
            
    except Exception as e:
        print(f"보스 템플릿 추가 오류: {e}")
        return False

def remove_boss_template(name: str, db_file: str) -> bool:
    """보스 템플릿 제거"""
    try:
        if name in boss_templates:
            del boss_templates[name]
        
        with get_db_connection(db_file) as conn:
            c = conn.cursor()
            c.execute("DELETE FROM boss_templates WHERE name = ?", (name,))
            conn.commit()
            return True
            
    except Exception as e:
        print(f"보스 템플릿 제거 오류: {e}")
        return False

def get_boss_templates() -> dict:
    """보스 템플릿 목록 반환"""
    return boss_templates.copy()

# =============================================================================
# 초기화 함수 (메인 모듈에서 호출)
# =============================================================================

def initialize_boss_legend_system(db_file: str):
    """보스 및 레전드 펫 시스템 초기화"""
    print("🔥 보스 및 레전드 펫 시스템 초기화 중...")
    init_boss_tables(db_file)
    load_data(db_file)
    print("✅ 보스 및 레전드 펫 시스템 초기화 완료!")

# =============================================================================
# 상태 확인 함수들
# =============================================================================

def get_system_status() -> dict:
    """시스템 상태 반환"""
    return {
        "boss_templates": len(boss_templates),
        "active_field_bosses": len(field_bosses),
        "active_world_boss": 1 if world_boss and world_boss.get("status") == "active" else 0,
        "active_debuffs": len(group_debuffs),
        "legend_owners": {k: v for k, v in legend_pet_owners.items() if v is not None}
    }

def get_field_boss_info(chat_id: int, db_file: str) -> dict:
    """필드보스 정보 조회"""
    try:
        if chat_id in field_bosses:
            boss = field_bosses[chat_id]
            now = datetime.datetime.now()
            spawn_time = datetime.datetime.fromisoformat(boss["spawn_time"])
            elapsed = now - spawn_time
            
            # 2시간 후 자동 소멸
            if elapsed.total_seconds() > 7200:
                del field_bosses[chat_id]
                return {"active": False}
            
            remaining = 7200 - elapsed.total_seconds()
            hours, remainder = divmod(remaining, 3600)
            minutes, _ = divmod(remainder, 60)
            time_left = f"{int(hours)}시간 {int(minutes)}분"
            
            return {
                "active": True,
                "name": boss["name"],
                "current_hp": boss["current_hp"],
                "max_hp": boss["max_hp"],
                "gold": boss["gold_reward"],
                "time_left": time_left,
                "participants": len(boss["participants"])
            }
        
        return {"active": False}
        
    except Exception as e:
        print(f"필드보스 정보 조회 오류: {e}")
        return {"active": False}

def get_world_boss_info(db_file: str) -> dict:
    """월드보스 정보 조회"""
    try:
        global world_boss
        
        if world_boss and world_boss.get("status") == "active":
            now = datetime.datetime.now()
            spawn_time = datetime.datetime.fromisoformat(world_boss["spawn_time"])
            elapsed = now - spawn_time
            
            # 6시간 후 자동 소멸
            if elapsed.total_seconds() > 21600:
                world_boss = None
                return {"active": False}
            
            remaining = 21600 - elapsed.total_seconds()
            hours, remainder = divmod(remaining, 3600)
            minutes, _ = divmod(remainder, 60)
            time_left = f"{int(hours)}시간 {int(minutes)}분"
            
            return {
                "active": True,
                "name": world_boss["name"],
                "current_hp": world_boss["current_hp"],
                "max_hp": world_boss["max_hp"],
                "gold": world_boss["gold_reward"],
                "debuff": world_boss["debuff_rate"],
                "time_left": time_left,
                "participants": len(world_boss["participants"])
            }
        
        return {"active": False}
        
    except Exception as e:
        print(f"월드보스 정보 조회 오류: {e}")
        return {"active": False}
