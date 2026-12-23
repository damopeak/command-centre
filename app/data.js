// SAMPLE DATA - placeholder figures for the design preview.
// Each block will be replaced by a live /api/ endpoint once the design is approved.
window.DATA = (() => {
  // Deterministic pseudo-random so the charts look the same on every reload
  let seed = 7;
  const rnd = () => (seed = (seed * 9301 + 49297) % 233280) / 233280;
  const series = (n, base, spread, trend = 0) =>
    Array.from({ length: n }, (_, i) => Math.max(0, Math.round(base + trend * i + (rnd() - 0.45) * spread)));

  return {
    user: { name: "" },

    // No demo figures: blanks until real Invenno data arrives
    fba: {
      today: { sales: null, profit: null, units: null, margin: null },
      month: { sales: null, profit: null, units: null, target: 3500 },
      deltas: { profit: 0, sales: 0, units: 0, margin: 0 },
      profit30: Array(30).fill(0),
      sales30: Array(30).fill(0),
      topProducts: [],
      alerts: [],
    },

    deals: {
      monitors: [
        { id: "argos", name: "Argos → Amazon", source: "Sourcing tool scans + price drops", status: "ok", lastRun: "2 min ago", leadsToday: 7, avgRoi: 34, hitRate: "4.1%" },
        { id: "tkmaxx", name: "TK Maxx → Amazon", source: "Sourcing tool scans", status: "ok", lastRun: "6 min ago", leadsToday: 3, avgRoi: 52, hitRate: "2.7%" },
        { id: "hukd", name: "HUKD Hot Deals", source: "Every 5 min · resale filter", status: "ok", lastRun: "1 min ago", leadsToday: 11, avgRoi: 27, hitRate: "8.9%" },
        { id: "leadsite", name: "LeadSite Deals", source: "New-lead notifier", status: "warn", lastRun: "42 min ago", leadsToday: 2, avgRoi: 45, hitRate: "—" },
        { id: "oabot", name: "OA Bot", source: "Python online-arbitrage scraper", status: "idle", lastRun: "Yesterday 23:10", leadsToday: 0, avgRoi: 0, hitRate: "—" },
      ],
      leads: [
        { time: "21:04", source: "Argos", title: "Dyson V8 Origin Cordless Vacuum", buy: 199.99, sell: 279.0, profit: 41.2, roi: 21, bsr: "1,204" },
        { time: "20:51", source: "HUKD", title: "LEGO Star Wars Millennium Falcon 75375", buy: 54.99, sell: 84.99, profit: 15.8, roi: 29, bsr: "312" },
        { time: "20:37", source: "TK Maxx", title: "Le Creuset Signature Casserole 24cm", buy: 129.99, sell: 249.0, profit: 68.4, roi: 53, bsr: "2,880" },
        { time: "20:12", source: "Argos", title: "Nintendo Switch Lite — Turquoise", buy: 169.99, sell: 199.99, profit: 9.6, roi: 6, bsr: "48" },
        { time: "19:58", source: "LeadSite", title: "Philips Sonicare 4100 Twin Pack", buy: 49.99, sell: 89.99, profit: 22.1, roi: 44, bsr: "655" },
        { time: "19:40", source: "HUKD", title: "Tefal Easy Fry Dual XXL", buy: 89.0, sell: 129.99, profit: 18.3, roi: 21, bsr: "1,977" },
        { time: "19:22", source: "Argos", title: "Barbie Dreamhouse 2024", buy: 149.99, sell: 219.0, profit: 30.7, roi: 20, bsr: "903" },
      ],
      leads7: series(7, 18, 10, 1),
    },

    jobs: {
      pipeline: [
        { label: "Scraped", n: 214 },
        { label: "Matched", n: 38 },
        { label: "Applied", n: 17 },
        { label: "Interview", n: 3 },
        { label: "Offer", n: 0 },
      ],
      appliedThisWeek: 6,
      matches: [
        { title: "Graduate Business Development Rep", company: "Sage", location: "Newcastle · Hybrid", salary: "£27–30k", rating: 92, posted: "Today" },
        { title: "SDR — UK&I", company: "HubSpot", location: "London · Hybrid", salary: "£32k + OTE", rating: 88, posted: "Today" },
        { title: "Junior Commercial Analyst", company: "Ocado Group", location: "Hatfield", salary: "£30k", rating: 84, posted: "1d" },
        { title: "Graduate Sales Executive", company: "Enterprise Mobility", location: "Multiple", salary: "£26k", rating: 79, posted: "2d" },
        { title: "BDR — Fintech", company: "Tide", location: "Remote UK", salary: "£30–35k", rating: 77, posted: "3d" },
      ],
      followUps: [
        { company: "Gartner", role: "Account Development Rep", due: "Today", stage: "Applied 9 days ago" },
        { company: "Salesforce", role: "Futureforce SDR", due: "Tomorrow", stage: "Phone screen done" },
        { company: "Rightmove", role: "Graduate Analyst", due: "Mon", stage: "Applied 6 days ago" },
      ],
    },

    isa: {
      provider: "Stocks & Shares ISA",
      value: 8642.37,
      invested: 7650.0,
      dayChange: 41.12,
      dayChangePct: 0.48,
      allowance: 20000,
      contributedThisYear: 3150,
      taxYearEnd: "5 Apr 2027",
      history: series(26, 7400, 220, 48),
      holdings: [
        { ticker: "VWRL", name: "Vanguard FTSE All-World ETF", value: 3920.4, cost: 3400, weight: 45.4, day: 0.6 },
        { ticker: "VUSA", name: "Vanguard S&P 500 ETF", value: 2510.75, cost: 2150, weight: 29.1, day: 0.9 },
        { ticker: "VMID", name: "Vanguard FTSE 250 ETF", value: 1104.12, cost: 1100, weight: 12.8, day: -0.3 },
        { ticker: "IGLT", name: "iShares UK Gilts ETF", value: 702.6, cost: 700, weight: 8.1, day: 0.1 },
        { ticker: "CASH", name: "Uninvested cash", value: 404.5, cost: 300, weight: 4.6, day: 0 },
      ],
      watchlist: [
        { ticker: "MSFT", price: "$431.20", day: 1.2 },
        { ticker: "NVDA", price: "$128.44", day: -2.1 },
        { ticker: "AMZN", price: "$212.67", day: 0.4 },
        { ticker: "ISF", price: "842.1p", day: 0.3 },
      ],
    },

    calendar: [
      // day offset from today, time, title, kind
      { d: 0, t: "09:30", title: "Argos collection — click & collect", kind: "fba" },
      { d: 0, t: "13:00", title: "Send FBA shipment FBA18XK2 (UPS pickup)", kind: "fba" },
      { d: 0, t: "16:00", title: "Follow up: Gartner ADR", kind: "job" },
      { d: 1, t: "10:00", title: "Salesforce — 2nd interview (Teams)", kind: "job" },
      { d: 1, t: "15:30", title: "Amazon delivery — packing supplies", kind: "life" },
      { d: 2, t: "11:00", title: "Wholesale call — Nilon trade account", kind: "fba" },
      { d: 3, t: "18:00", title: "Gym", kind: "life" },
      { d: 4, t: "09:00", title: "Monthly profit review", kind: "fba" },
      { d: 4, t: "14:00", title: "Dentist", kind: "life" },
      { d: 5, t: "12:00", title: "Car boot sourcing", kind: "fba" },
    ],

    feed: [
      { icon: "bolt", tint: "green", title: "New lead: Le Creuset Casserole — 53% ROI", meta: "TK Maxx monitor · 20:37" },
      { icon: "briefcase", tint: "accent", title: "5 new job matches above 75%", meta: "Job scraper · 07:02" },
      { icon: "alert", tint: "red", title: "Oral-B iO6 is out of stock", meta: "SellerNinja · 18:15" },
      { icon: "pound", tint: "blue", title: "Reimbursement approved — £38.20", meta: "SellerNinja · 14:51" },
      { icon: "clock", tint: "amber", title: "LeadSite notifier hasn't checked in for 42 min", meta: "System · 20:25" },
    ],
  };
})();
