"""確定ランタイムから大会別ベスト8を投影する。進行・結果の再計算はしない。"""
from .competition_records import main_runtime as direct_main_runtime


FINISHES = ('優勝', '準優勝', 'ベスト4', 'ベスト8')


def result_main(scheduled):
    """シード決定→予選→MAINの複合方式も、予選内部の確定MAINを参照する。"""
    main = direct_main_runtime(scheduled)
    if main is None:
        qualifier = getattr(scheduled.runtime, 'qualifier_runtime', None)
        main = getattr(qualifier, 'main_runtime', None)
    return main


def results_decided(scheduled) -> bool:
    """大会の結果が確定したか（記録の画面の「完了」：大会も本大会も終わった）。"""
    main = result_main(scheduled) if scheduled is not None else None
    return scheduled is not None and scheduled.is_complete and main is not None and main.is_complete


def competition_status(season, cid) -> str:
    """記録の画面と同じ大会の状況：「完了」「進行中」「未開催」「記録なし」（終わったが本大会の確定結果がない）。"""
    return _status_and_start(season, cid)[0]


def _status_and_start(season, cid) -> tuple[str, str]:
    scheduled = season.competitions.get(cid)
    calendar = season.calendar_rows.get(cid, {})
    days = [calendar.get('start_date', '')]
    days += [dates[0] for dates in getattr(season, 'stage_date_lists', {}).get(cid, {}).values() if dates]
    if scheduled is not None:
        days += [m.match_date for m in scheduled.matches.values()]
    start = min(filter(None, days), default='')
    today = season.current_date.isoformat()
    if results_decided(scheduled):
        return '完了', start
    if scheduled is not None and scheduled.is_complete:
        return '記録なし', start  # MAINの確定結果がないものを試合から推測しない
    if ((scheduled is not None and any(
            m.status != 'pending' or m.match_date <= today for m in scheduled.matches.values()))
            or (start and start <= today)):
        return '進行中', start
    return '未開催', start


def best8_record(season, cid, name=''):
    scheduled = season.competitions.get(cid)
    calendar = season.calendar_rows.get(cid, {})
    main = result_main(scheduled) if scheduled is not None else None
    status, start = _status_and_start(season, cid)
    groups = {finish: [] for finish in FINISHES}
    if status == '完了':
        ids = ([main.champion_school_id], [main.runner_up_school_id],
               main.eliminated_by_round.get(main.total_rounds - 1, []) if main.total_rounds >= 2 else [],
               main.eliminated_by_round.get(main.total_rounds - 2, []) if main.total_rounds >= 3 else [])
        third = main.matches.get(getattr(main, 'third_place_match_id', '')) if main.total_rounds >= 2 else None
        places = {}
        if third is not None and third.status == 'completed':
            # 3位決定戦をした大会は、ベスト4を3位・4位の順に並べる（到達はベスト4のまま）
            places = {third.winner: '3位', third.loser: '4位'}
            ids = ids[:2] + ([third.winner, third.loser],) + ids[3:]
        seen = set()
        for finish, schools in zip(FINISHES, ids):
            for sid in schools:
                if not sid or sid in seen:
                    continue
                seen.add(sid)
                # 改称前の結果は当時の名前で表示する。予選の日付は使わない。
                days = [m.match_date for m in scheduled.matches.values()
                        if m.stage_code == 'MAIN' and m.status == 'completed'
                        and sid in (m.team1_id, m.team2_id) and m.match_date]
                entry = {'school_id': sid, 'date': max(days, default=calendar.get('end_date') or start)}
                if sid in places and finish == 'ベスト4':
                    entry['place'] = places[sid]
                groups[finish].append(entry)
    return {'school_year': season.year, 'competition_id': cid,
            'competition_name': name or (scheduled.competition_name if scheduled else ''),
            'status': status, 'groups': groups}


def season_best8(season, names=None):
    return [best8_record(season, cid, (names or {}).get(cid, ''))
            for cid in season.annual_templates]


def entrants_record(season, cid, repo, name=''):
    """正式なMAIN登録と保存済み進出情報を投影する。予選参加校は含めない。"""
    from .competition_records import _finish
    record = best8_record(season, cid, name)
    record.pop('groups')
    scheduled = season.competitions.get(cid)
    main = result_main(scheduled) if scheduled is not None else None
    calendar = season.calendar_rows.get(cid, {})
    start = calendar.get('start_date', '')
    end = calendar.get('end_date', '')
    record.update(entrants=[], main_confirmed=main is not None, start_date=start, end_date=end)
    if main is None:
        return record
    routes = {}
    for field in ('qualification_resolutions', 'regional_feeder_resolutions'):
        for resolution in getattr(season, field, ()):
            if resolution.destination_competition_id == cid and resolution.status == 'PASS':
                for sid in resolution.resolved_school_ids:
                    routes.setdefault(sid, []).append({
                        'competition_id': resolution.source_competition_id,
                        'prefecture_code': getattr(resolution, 'source_prefecture_code', '')})
    # 選抜の21世紀枠・神宮枠（選考の記録から。年度を閉じたあとは小さな索引に残す）
    basis = next((dict(entry.get('selection_basis') or {})
                  for entry in getattr(season, 'history', None) or ()
                  if entry.get('action') == 'select_invitational'
                  and entry.get('competition_id') == cid), {})
    for sid in dict.fromkeys(main.entrant_school_ids):
        days = [m.match_date for m in scheduled.matches.values() if m.stage_code == 'MAIN'
                and m.status == 'completed' and sid in (m.team1_id, m.team2_id) and m.match_date]
        record['entrants'].append({'school_id': sid, 'date': max(days, default=start),
            'prefecture_code': repo.schools.get(sid, {}).get('prefecture_code', ''),
            'entry_type': 'MAIN', 'routes': routes.get(sid, []),
            'finish': _finish(main, sid)[0] if record['status'] == '完了' else ''})
        if basis.get(sid):
            record['entrants'][-1]['selection_basis'] = basis[sid]
    return record


def season_entrants(season, repo, names=None):
    return [entrants_record(season, cid, repo, (names or {}).get(cid, ''))
            for cid in season.annual_templates]
