# Held-out first run (not rewritten)

Run once on 29 Nov 2026 with `lgc lab heldout`; results in `reports/heldout.json`, hash in `reports/heldout.lock`
(`f90059ff…5c67660`). The held-out worlds (seeds 11, 12, 13) were not run before this, and nothing in `src/lgc` or
`config/` changed after it.

What it showed:

1. **Colloquial questions cost accuracy, the mix did not.** The assistant answered 94.3% right against 96.2% on
   dev. Re-weighted to the dev question mix it is 93.1%, so the harder mix is not the reason. Half the held-out
   questions were colloquial (dev: 30%), and confidently wrong answers rose from 3.7% to 5.6%. Most were misread
   questions: the right number for the wrong metric or period, which the number check cannot catch.
2. **Why-questions did not generalise.** 71% right on held-out (19 questions over three worlds), no better than the
   status quo; the large model alone got 77%. When a client had a supplier price rise and a large new supplier in
   the same months, the supplier-share decomposition named the new supplier. A price-times-volume decomposition per
   supplier is the fix; it is not built.
3. **Classical detectors missed a third of the changes.** With peer filtering they caught 65% (dev 74%), and
   missed most late payers (33%) and supplier price rises (40%). Having a model review a lower-threshold candidate
   list caught 79% for USD 2 per 1,000 clients a month, with more false alarms (3.5 against 1.3 per 100
   client-months). A model reading every client's summary caught as many for seven times the cost and raised the
   most false alarms.
4. **The team-written eval set understated a regression four times over.** Moving everything to the small model
   lost 2 points on the team's clean questions, 8 points on the banker-corrections set, and 8.6 points on the
   held-out live questions.
