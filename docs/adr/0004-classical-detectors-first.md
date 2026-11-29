# ADR 0004: Classical detectors find changes; a model may review them

Status: accepted

Reading every client's monthly summary with a model costs money every month, misses some changes and raises many
false alarms, most of them industry-wide moves. Robust z-scores (median and MAD, baseline ending three months
back) on DSO, gross margin, customer concentration, new-supplier spend, foreign-currency share and cash flow find
most changes for free; filtering moves most of the industry shares cuts false alarms. A model reviewing a
lower-threshold candidate list catches more changes for a small cost but lets more false alarms through.
