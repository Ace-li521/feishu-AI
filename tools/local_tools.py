"""本地工具实现"""
import json
import re
from feishu_bot_simple.core.logger import logger
from feishu_bot_simple.core.config import IDENTITY_STORE_ID, GROUP_NAME

# AWS 客户端（可选）
try:
    import boto3
    aws_client = boto3.client('identitystore')
    AWS_ENABLED = True
except:
    AWS_ENABLED = False
    logger.warning("[Tools] AWS 未配置，Kiro 功能将使用模拟模式")


COMMON_SURNAMES = [
    'zhang', 'wang', 'li', 'zhao', 'liu', 'chen', 'yang', 'huang', 'zhou', 'wu',
    'xu', 'sun', 'hu', 'zhu', 'gao', 'lin', 'he', 'guo', 'ma', 'luo', 'liang',
    'song', 'zheng', 'xie', 'han', 'tang', 'feng', 'yu', 'dong', 'xiao', 'cheng',
    'cao', 'yuan', 'deng', 'pan', 'cai', 'jiang', 'shen', 'peng', 'lu', 'su',
    'wei', 'fu', 'qin', 'gu', 'dai', 'meng', 'xue', 'ye', 'yan', 'du'
]


def parse_name_from_email(email: str) -> tuple:
    """从邮箱解析姓名"""
    username = email.split('@')[0].strip()
    base_name = re.sub(r'[0-9]+', '', username)
    if len(base_name) < 2:
        return username, username, ""
    for surname in COMMON_SURNAMES:
        if base_name.lower().startswith(surname.lower()):
            return username, base_name[len(surname):], surname
    return username, base_name[1:], base_name[:1]


def create_kiro_user(emails: list) -> str:
    """开通 Kiro 权限"""
    if not emails:
        return "❌ 请提供邮箱地址"
    
    results = []
    for email in emails:
        if not AWS_ENABLED:
            results.append(f"[模拟] ✅ {email} 开通成功")
            continue
        
        username, first_name, last_name = parse_name_from_email(email)
        try:
            # 创建用户
            try:
                response = aws_client.create_user(
                    IdentityStoreId=IDENTITY_STORE_ID,
                    UserName=username,
                    DisplayName=f"{first_name} {last_name}",
                    Name={'GivenName': first_name, 'FamilyName': last_name},
                    Emails=[{'Value': email, 'Primary': True}]
                )
                user_id = response['UserId']
                user_status = "创建成功"
            except aws_client.exceptions.ConflictException:
                resp = aws_client.list_users(
                    IdentityStoreId=IDENTITY_STORE_ID,
                    Filters=[{'AttributePath': 'UserName', 'AttributeValue': username}]
                )
                if resp['Users']:
                    user_id = resp['Users'][0]['UserId']
                    user_status = "用户已存在"
                else:
                    results.append(f"❌ {email} 用户已存在但获取ID失败")
                    continue
            
            # 获取组 ID
            group_resp = aws_client.list_groups(
                IdentityStoreId=IDENTITY_STORE_ID,
                Filters=[{'AttributePath': 'DisplayName', 'AttributeValue': GROUP_NAME}]
            )
            if not group_resp['Groups']:
                results.append(f"❌ 找不到组 {GROUP_NAME}")
                continue
            group_id = group_resp['Groups'][0]['GroupId']
            
            # 加入组
            try:
                aws_client.create_group_membership(
                    IdentityStoreId=IDENTITY_STORE_ID,
                    GroupId=group_id,
                    MemberId={'UserId': user_id}
                )
                results.append(f"✅ {email} 开通成功！({user_status})")
            except aws_client.exceptions.ConflictException:
                results.append(f"✅ {email} 已有权限")
        except Exception as e:
            results.append(f"❌ {email} 失败: {str(e)}")
    
    return "\n".join(results)


class OncallTools:
    """值班相关工具"""
    
    def __init__(self):
        self.schedule_manager = None
        self.feishu_api = None
    
    def set_deps(self, schedule_manager=None, feishu_api=None):
        self.schedule_manager = schedule_manager
        self.feishu_api = feishu_api
    
    def get_oncall_schedule(self, date: str = None, shift: str = None) -> str:
        if not self.schedule_manager:
            return json.dumps({"error": "值班表未初始化"}, ensure_ascii=False)
        result = self.schedule_manager.get_oncall_persons(date=date, shift=shift)
        return json.dumps(result, ensure_ascii=False)
    
    def create_sre_group(self, oncall_persons: list, question_summary: str, 
                         original_question: str, user_id: str, user_name: str) -> str:
        if not self.feishu_api:
            return json.dumps({"error": "飞书 API 未初始化"}, ensure_ascii=False)
        result = self.feishu_api.create_group_and_notify(
            questioner_open_id=user_id,
            questioner_name=user_name,
            oncall_persons=oncall_persons,
            question_summary=question_summary,
            original_question=original_question,
        )
        return json.dumps(result, ensure_ascii=False)


    def set_oncall_override(self, date: str, shift: str, name: str, 
                           username: str = "", open_id: str = "") -> str:
        if not self.schedule_manager:
            return json.dumps({"error": "值班表未初始化"}, ensure_ascii=False)
        result = self.schedule_manager.set_override(
            date=date, shift=shift, name=name, username=username, open_id=open_id
        )
        return json.dumps(result, ensure_ascii=False)


oncall_tools = OncallTools()
