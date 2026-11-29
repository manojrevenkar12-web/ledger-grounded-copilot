# ADR 0003: Banker corrections become eval cases, and changes are judged per case

Status: accepted

A team-written eval set has clean phrasing and mostly simple lookups. Banker corrections carry the real mix:
colloquial wording, months that have not synced, forecasts. Every correction becomes a case. A change is judged
on the same cases before and after: paired bootstrap interval on the accuracy difference and the count of answers
that flipped each way ("better", "worse", "just different", "no measurable change"). Accuracy is also reported
re-weighted to a fixed question mix, so a change in mix is not read as a change in quality.
