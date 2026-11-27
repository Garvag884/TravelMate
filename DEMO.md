# TravelMate: 2-minute demo script

Open the live site before you start, and run one trip once so the server is warm (Render's free plan sleeps).

## 0:00 to 0:20: the idea
"TravelMate is a crew of four AI agents that plan a trip together: Intake reads your request, Transport &
Stay compares routes and places to sleep, Sightseeing plans each day by area, and the Budget & Rebalancer
keeps everything inside your budget. It runs on free tools only."

## 0:20 to 1:00: tight budget, so the agents negotiate (preset 2)
1. Click **Goa on a tight budget**, then press Enter.
2. Point at the chat while the crew works: each agent posts what it did, a handoff you can see.
3. Read the Budget lines: "₹32,453 planned against ₹24,000 → over by ₹8,453", then the swaps
   (guest house → hostel, train → bus, standard → budget meals) each with its saving, and "Rebalanced, ₹2,399 buffer left".
4. Scroll to the **Budget** card: transport, stay, sightseeing and food, the total, the buffer,
   and "What the rebalancer changed".

## 1:00 to 1:35: dynamic replanning, only affected agents re-run
1. Click **Make day 2 slower**. The chat says "Re-running Budget & Rebalancer only", and day 2 loses its last stop.
2. Click **Add a day**. This time Transport & Stay, Sightseeing and Budget all re-run, because nights and days changed.
3. Tap the most expensive hotel. "Kept your stay as chosen": the rebalancer never overrides you.

## 1:35 to 1:50: map, swap, undo, share (pick one or two if short on time)
1. Point at the **day map**: numbered pins in visiting order, "S" is the stay.
2. Tap a **swap idea**: it joins the day, the day is re-timed, and only the Budget agent re-runs.
3. Tap **Undo** to restore it instantly.
4. Tap **Share this plan** and open the link on a phone: the same plan, still editable.

## 1:50 to 2:00: live prices and honesty
1. In the trip brief pick a **start date**, then press **Check live prices**: real Google Flights and Google Hotels
   prices appear with a green "Live" mark and the time they were fetched (free SerpApi plan, cached).
2. Close with: "Every number is labelled live or estimated, the free quota is protected, and with no internet
   the app still plans with curated data."

## Backup presets
- **Jaipur, 4 days from Delhi:** fits the budget, so no swaps (shows the calm path).
- **Kerala in February:** a month without dates becomes "February 2027"; places come from general ideas.

## If something goes wrong
- Map services slow? The Budget card says "Incomplete" and the plan still shows days. Say so and move on.
- Live check used up? The page says so; the estimates still work.
