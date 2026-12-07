"""A360 taskbot JSON을 a360kit 규약의 Python 코드로 바꾸는 변환기 (시제품).

    python -m a360convert bot.json -o out_dir/

결과: out_dir/main.py, out_dir/conversion_report.json
변환 규칙이 없는 action은 TODO와 원본 속성을 주석으로 남기고 NotImplementedError를 던진다.
"""
__version__ = "0.1.0"
