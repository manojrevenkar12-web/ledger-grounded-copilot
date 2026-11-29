# ADR 0002: Every number is checked before a banker sees it

Status: accepted

Models return structured output (the numbers and names they cite), and the assistant renders the words. Each
number must match a tool value (0.5% or 0.1 point); names must match the ranking or be among the suppliers that
moved the margin. A failed draft is retried once on the strongest model, then replaced by the tool values. This
makes the cheap model safe for copying numbers and leaves judgement (which supplier explains a margin drop) to
routing. It does not catch a misunderstood question; the answer restates metric, period and definition so a
banker can.
