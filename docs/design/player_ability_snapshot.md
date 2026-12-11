# PlayerAbilitySnapshot 設計 v1

作成日: 2026-10-07

## 目的

Stage 13AのPlayer本体から能力を分離し、ある時点の能力を再現可能なsnapshotとして保持する。

## 識別情報

- player_id
- school_id
- reference_year
- academic_year
- primary_position
- generation_seed

## Config provenance

能力snapshotにはseedだけでなく以下を保存する。

### Ability catalog
- catalog_config_id
- catalog_revision
- catalog_sha256

### Scale
- scale_config_id
- scale_revision
- scale_sha256

### Generation
- generation_config_id
- generation_revision
- generation_sha256

同じseedでもconfigが変われば生成結果が変わるため、完全再現にはconfig provenanceが必要。

## 全選手が持つ能力

投手を含む全選手が次を持つ。

- contact
- power
- plate_discipline
- strikeout_resistance
- bunt
- speed
- baserunning
- stealing
- arm_strength
- fielding
- throwing
- position_aptitude

高校野球では投手も打席に立つため、投手を投球専用モデルにしない。

## 捕手専用

primary_position=C の選手だけ:

- catching
- game_calling

その他の選手では null。

## 投手専用

primary_position=P の選手だけ:

- velocity_kmh
- control
- stamina
- stuff
- strikeout
- groundball
- composure
- pitch_repertoire

その他では null / empty。

## 守備位置適性

対象:

- P
- C
- 1B
- 2B
- 3B
- SS
- LF
- CF
- RF

主守備位置は高適性分布、その他はuntrained分布から生成する。

将来secondary positionモデルを追加するときは、untrained→secondaryの中間分布をconfig側へ追加する。

## 球種

投手はストレート（four_seam、必須）と変化球1〜5つ（在学中に増える）。詳細は `game_definition.md` §3.1 の「球種」。

- 入学時の変化球の数・種類（投げる腕ごとの重み）・投げる割合は `player_generation_v1` の `pitch_repertoire`
- 在学中に覚える変化球は `player_growth_v1` の `pitch_learning`（覚える確率など）。覚える球種の選び方と変化球の上限は、名簿の生成・検証と同じ `pitch_repertoire`（使っている設定の `PlayerAbilityGenerator.pitch_mix`）に従う
- 各球種にquality / command / usage
- usage合計=100

## RNG

選手1人に1個（ADR-045）。学校ごとの生成（`school_intake_v1:player:{entry_year}:{school_id}:{roster_no}`）では、
守備位置の適性 → 球種（数・種類・割合）→ 素質 → 能力 → 左右の特性 の順に同じ列から引く。
基準の生成だけを使うとき（学校の成分なし）は `player_ability_v2:{reference_year}:{player_id}`。
捕手・投手の能力と球種は、その守備位置でなくても引いて捨てる（どの選手も同じ数だけ引く）。

能力Aの生成ロジックを変更しても能力Bまで不必要に変化しにくい。

## Snapshotは成績ではない

snapshotに以下を入れない。

- 打率
- 本塁打
- OPS
- 防御率
- 奪三振数
- 勝敗

これらはPlayerGameStats / SeasonStatsへ置く。

## Snapshotは状態でもない

以下も別モデル。

- fatigue
- condition
- injury_status

能力snapshotを疲労で直接書き換えない。


## Stage 13B-4 school-aware生成

Stage 13B-2の `PlayerAbilityGenerator` はbaselineとして維持する。

通常のゲーム生成では `SchoolAwarePlayerAbilityGenerator` がbaseline snapshotへ `SchoolIntakeProfile` を適用し、`IntakeAdjustedPlayerAbilitySnapshot` を生成する。

追加provenance:

- intake_config_id
- intake_config_revision
- intake_config_sha256
- intake_program_quality_z
- intake_cohort_quality_z
- intake_quality_z

学校差はこの選手snapshotの時点で表現し、TeamStrengthへ固定bonusを後付けしない。
