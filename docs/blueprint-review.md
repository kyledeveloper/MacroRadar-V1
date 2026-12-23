# 流程图验收 / Workflow receipts

These checks cover the proposed workflow diagrams only. They do not validate the runtime or market data.
验收仅覆盖交互流程图，未验证业务程序或真实行情。

## 中文

- diagram_type: workflow
- output: docs/arch-zh.html
- specification_sha256: d9baad7c72e85fc9c0bb5bb2d0c9b414d32a0d1dd0c68b2532b3638790b93c7b (3664 bytes)
- artifact_sha256: a0971baa492ca03e28df5ac44a2952f9cbf6d1c652e83287e1ee629bf75f7b5a (806121 bytes)
- validation: 9/9 showcase, 0 errors, 0 warnings
- browser_evidence: passed
- visual_review: passed
- correction_rounds: 2
- Screenshot review: 1440×900 light, 2048×1320 dark. The three lanes, units, branch labels and summary cards fit. Search, focus and exports were not manually exercised.

## English

- diagram_type: workflow
- output: docs/arch-en.html
- specification_sha256: b6ea3b295e1f38f185a0ea60d0599d88a94b17fdc51cad06596b5428fbd030f3 (3498 bytes)
- artifact_sha256: 10c7e56daebcff39acb5884e90d45e8252fc26b79090d7a3eed1a34afcd211f2 (806010 bytes)
- validation: 9/9 showcase, 0 errors, 0 warnings
- browser_evidence: passed
- visual_review: passed
- correction_rounds: 1
- Screenshot review: 1440×900 dark, 2048×1320 light. The three lanes, units, branch labels and summary cards fit. Search, focus and exports were not manually exercised.

## Commands / 检查

Run from the source repository, substituting zh and en for LANG_CODE.

```sh
node .agents/skills/archify/bin/archify.mjs validate workflow ../MacroRadar-V1/docs/standalone-LANG_CODE.workflow.json --quality showcase --json
node .agents/skills/archify/bin/archify.mjs deliver workflow ../MacroRadar-V1/docs/standalone-LANG_CODE.workflow.json ../MacroRadar-V1/docs/arch-LANG_CODE.html --quality showcase --json
node .agents/skills/archify/bin/archify.mjs visual-check ../MacroRadar-V1/docs/arch-LANG_CODE.html --json
```

PASSED · Final validation, delivery, Chrome containment at 1440×900, 1600×1000, 1920×1080 and 2048×1320, plus light and dark endpoint captures. The screenshots were reviewed separately as described above.

FAILED · Superseded English draft had three long labels. The first Chinese browser check reported overflow at 1440×900. Wider columns resolved the issue. Final checks also include localized legend names.

SKIPPED · None for the final diagram scope.

NOT RUN · Application tests, production build and live collection pending design approval.

