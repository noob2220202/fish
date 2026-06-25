# 1. buff_system_telegram.py 전체 점검 버전
from datetime import datetime, timedelta
import asyncio
from telegram import Update
from telegram.ext import ContextTypes, MessageHandler, filters

class BuffSystem:
    def __init__(self):
        # 그룹별 버프 상태 저장
        self.active_buffs = {}
        print("[BUFF INIT] BuffSystem instance created")
        
    def get_group_buffs(self, chat_id):
        """그룹의 현재 버프 상태 반환"""
        print(f"[BUFF] Getting buffs for chat_id: {chat_id}")
        if chat_id not in self.active_buffs:
            self.active_buffs[chat_id] = {
                'exp_multiplier': 1,
                'gold_multiplier': 1,
                'bonus_chance': 0,
                'exp_end_time': None,
                'gold_end_time': None,
                'bonus_end_time': None
            }
        return self.active_buffs[chat_id]
    
    async def activate_buff(self, chat_id, buff_type):
        """버프 활성화"""
        print(f"[BUFF] Activating {buff_type} buff for chat_id: {chat_id}")
        buffs = self.get_group_buffs(chat_id)
        current_time = datetime.now()
        end_time = current_time + timedelta(minutes=30)
        
        if buff_type == "경험치":
            if buffs['exp_end_time'] and buffs['exp_end_time'] > current_time:
                return False, f"이미 경험치 버프가 활성화되어 있습니다. (남은 시간: {self.get_remaining_time(buffs['exp_end_time'])})"
            
            buffs['exp_multiplier'] = 2
            buffs['exp_end_time'] = end_time
            print(f"[BUFF] EXP buff activated until {end_time}")
            
            asyncio.create_task(self.auto_deactivate_buff(chat_id, "경험치", 30))
            return True, "🎯 경험치 2배 버프가 30분간 활성화되었습니다!"
            
        elif buff_type == "골드":
            if buffs['gold_end_time'] and buffs['gold_end_time'] > current_time:
                return False, f"이미 골드 버프가 활성화되어 있습니다. (남은 시간: {self.get_remaining_time(buffs['gold_end_time'])})"
            
            buffs['gold_multiplier'] = 2
            buffs['gold_end_time'] = end_time
            print(f"[BUFF] Gold buff activated until {end_time}")
            
            asyncio.create_task(self.auto_deactivate_buff(chat_id, "골드", 30))
            return True, "💰 골드 2배 버프가 30분간 활성화되었습니다!"
            
        elif buff_type == "추가":
            if buffs['bonus_end_time'] and buffs['bonus_end_time'] > current_time:
                return False, f"이미 보너스 버프가 활성화되어 있습니다. (남은 시간: {self.get_remaining_time(buffs['bonus_end_time'])})"
            
            buffs['bonus_chance'] = 1.0  # 100% 확률
            buffs['bonus_end_time'] = end_time
            print(f"[BUFF] Bonus buff activated until {end_time}")
            
            asyncio.create_task(self.auto_deactivate_buff(chat_id, "추가", 30))
            return True, "🐟 보너스 물고기 100% 버프가 30분간 활성화되었습니다!"
            
        else:
            return False, "올바른 버프 타입을 입력해주세요: 경험치, 골드, 추가"
    
    async def auto_deactivate_buff(self, chat_id, buff_type, minutes):
        """지정된 시간 후 버프 자동 해제"""
        await asyncio.sleep(minutes * 60)
        
        if chat_id in self.active_buffs:
            buffs = self.active_buffs[chat_id]
            
            if buff_type == "경험치":
                buffs['exp_multiplier'] = 1
                buffs['exp_end_time'] = None
            elif buff_type == "골드":
                buffs['gold_multiplier'] = 1
                buffs['gold_end_time'] = None
            elif buff_type == "추가":
                buffs['bonus_chance'] = 0
                buffs['bonus_end_time'] = None
            print(f"[BUFF] {buff_type} buff deactivated for chat_id: {chat_id}")
    
    def get_remaining_time(self, end_time):
        """버프 남은 시간 계산"""
        if not end_time:
            return "0분"
        
        remaining = end_time - datetime.now()
        if remaining.total_seconds() <= 0:
            return "0분"
        
        minutes = int(remaining.total_seconds() / 60)
        seconds = int(remaining.total_seconds() % 60)
        
        if minutes > 0:
            return f"{minutes}분 {seconds}초"
        else:
            return f"{seconds}초"
    
    def get_buff_status(self, chat_id):
        """현재 버프 상태 텍스트 반환"""
        buffs = self.get_group_buffs(chat_id)
        current_time = datetime.now()
        
        status_text = "🎯 <b>현재 버프 상태</b>\n\n"
        
        # 경험치 버프
        if buffs['exp_end_time'] and buffs['exp_end_time'] > current_time:
            status_text += f"✅ 경험치 버프: 활성화 (2배)\n⏱️ 남은 시간: {self.get_remaining_time(buffs['exp_end_time'])}\n\n"
        else:
            status_text += "❌ 경험치 버프: 비활성화\n\n"
        
        # 골드 버프
        if buffs['gold_end_time'] and buffs['gold_end_time'] > current_time:
            status_text += f"✅ 골드 버프: 활성화 (2배)\n⏱️ 남은 시간: {self.get_remaining_time(buffs['gold_end_time'])}\n\n"
        else:
            status_text += "❌ 골드 버프: 비활성화\n\n"
        
        # 보너스 버프
        if buffs['bonus_end_time'] and buffs['bonus_end_time'] > current_time:
            status_text += f"✅ 보너스 물고기: 활성화 (100% 확률)\n⏱️ 남은 시간: {self.get_remaining_time(buffs['bonus_end_time'])}"
        else:
            status_text += "❌ 보너스 물고기: 비활성화"
        
        return status_text
    
    def apply_buffs(self, chat_id, base_exp, base_gold):
        """버프 적용 후 경험치와 골드 반환"""
        print(f"[BUFF APPLY] Called with chat_id={chat_id}, exp={base_exp}, gold={base_gold}")
        
        buffs = self.get_group_buffs(chat_id)
        current_time = datetime.now()
        
        print(f"[BUFF APPLY] Current buffs: {buffs}")
        
        # 경험치 버프 적용
        if buffs['exp_end_time'] and buffs['exp_end_time'] > current_time:
            exp = base_exp * buffs['exp_multiplier']
            print(f"[BUFF APPLY] EXP buff active: {base_exp} -> {exp}")
        else:
            exp = base_exp
            print(f"[BUFF APPLY] No EXP buff")
        
        # 골드 버프 적용
        if buffs['gold_end_time'] and buffs['gold_end_time'] > current_time:
            gold = base_gold * buffs['gold_multiplier']
            print(f"[BUFF APPLY] Gold buff active: {base_gold} -> {gold}")
        else:
            gold = base_gold
            print(f"[BUFF APPLY] No Gold buff")
        
        return int(exp), int(gold)
    
    def should_give_bonus(self, chat_id):
        """보너스 물고기를 줄지 결정"""
        print(f"[BUFF BONUS] Checking bonus for chat_id: {chat_id}")
        buffs = self.get_group_buffs(chat_id)
        current_time = datetime.now()
        
        if buffs['bonus_end_time'] and buffs['bonus_end_time'] > current_time:
            print(f"[BUFF BONUS] Bonus active!")
            return True
        print(f"[BUFF BONUS] No bonus")
        return False


# 전역 버프 시스템 인스턴스
buff_system = BuffSystem()
print("[BUFF] Global buff_system instance created")

# 관리자 ID 저장용
ADMINS = []

# 텔레그램 명령어 핸들러
async def buff_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """관리자 전용 버프 명령어"""
    print(f"[BUFF CMD] Called by {update.effective_user.id} in chat {update.effective_chat.id}")
    
    # 관리자 확인
    if update.effective_user.id not in ADMINS:
        print(f"[BUFF CMD] User {update.effective_user.id} not in ADMINS: {ADMINS}")
        await update.message.reply_text("❌ 이 명령어는 관리자만 사용할 수 있습니다!")
        return
    
    # 그룹 채팅인지 확인
    if update.effective_chat.type not in ['group', 'supergroup']:
        print(f"[BUFF CMD] Wrong chat type: {update.effective_chat.type}")
        await update.message.reply_text("❌ 이 명령어는 그룹에서만 사용 가능합니다!")
        return
    
    # 명령어 파싱
    text = update.message.text
    parts = text.split()
    
    chat_id = update.effective_chat.id
    
    if len(parts) == 1:  # /버프
        status_text = buff_system.get_buff_status(chat_id)
        await update.message.reply_text(status_text, parse_mode='HTML')
        return
    
    if len(parts) == 2:  # /버프 타입
        buff_type = parts[1]
        success, message = await buff_system.activate_buff(chat_id, buff_type)
        await update.message.reply_text(message, parse_mode='HTML')


def initialize(admins, application=None):
    """버프 시스템 초기화 (fishing9.py에서 호출)"""
    global ADMINS
    ADMINS = admins
    
    print(f"[BUFF INIT] Initializing with ADMINS: {ADMINS}")
    print(f"[BUFF INIT] buff_system object: {buff_system}")
    
    # application이 전달되면 자동으로 핸들러 등록
    if application:
        try:
            application.add_handler(MessageHandler(
                filters.Regex(r"^/버프"),
                buff_command
            ), group=1)
            print("✅ 버프 시스템 핸들러 자동 등록 완료")
        except Exception as e:
            print(f"⚠️ 버프 핸들러 자동 등록 실패: {e}")
            print("main() 함수에서 수동으로 등록해주세요.")
    
    # 외부에서 사용할 함수들 반환
    return {
        "buff_command": buff_command,
        "apply_buffs": buff_system.apply_buffs,
        "should_give_bonus": buff_system.should_give_bonus,
        "get_buff_status": buff_system.get_buff_status
    }
