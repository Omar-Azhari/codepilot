# quayside-dock

Books loading-dock appointments for the Quayside fulfilment centre: carriers request a
delivery window, the scheduler picks a dock that fits the trailer type, pallet count and
hazmat requirements, and the dock office sees the day's bookings in a small web client.

```
npm install
npm test
DATABASE_URL=postgres://localhost/quayside npm start
```

Synthetic project: written as an analysis fixture for CodePilot. Company, carriers and
people are fictional.
