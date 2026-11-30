"""Choose one request contract before any protected key or model is available."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

import execution_profiles


HERE = Path(__file__).resolve().parent
COURSES = frozenset(('TB', 'RL', 'DR', 'MS'))


def select_request(request):
    if not isinstance(request, dict):
        raise ValueError('production_request_object')
    schema = request.get('schema')
    if schema == 'park-sojeong-request/v1':
        if request.get('execution_profile') != 'park_sojeong':
            raise ValueError('production_request_profile')
        execution_profiles.validate_request(request, 'park_sojeong')
        lesson = request.get('lesson_id')
        if not isinstance(lesson, str) or not re.fullmatch(r'(TB|RL|DR|MS)-[0-9]{3}', lesson):
            raise ValueError('production_request_lesson')
        course = lesson[:2]
        if 'course' in request and request['course'] != course:
            raise ValueError('production_request_course')
        return {'profile': 'park_sojeong', 'course': course, 'lesson_id': lesson}
    if schema != 'bora-fp32-request/v1' or request.get('execution_profile', 'eager') != 'eager':
        raise ValueError('production_request_profile')
    course = request.get('course')
    if not isinstance(course, str) or course not in COURSES:
        raise ValueError('production_request_course')
    # The existing FP32 preflight/config continues to validate all legacy fields.
    return {'profile': 'eager', 'course': course, 'lesson_id': ''}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request', type=Path, default=HERE / 'request.json')
    parser.add_argument('--github-output', type=Path)
    args = parser.parse_args(argv)
    selected = select_request(json.loads(args.request.read_text(encoding='utf-8')))
    if args.github_output is not None:
        with args.github_output.open('a', encoding='utf-8') as output:
            for name, value in selected.items():
                output.write(f'{name}={value}\n')
    print(json.dumps(selected, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
