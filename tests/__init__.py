"""테스트가 뒤에서 도는 모델 호출(dash.py rank)을 띄우지 않게 함"""
import os

os.environ.setdefault("WORK_DASHBOARD_RANK", "off")
