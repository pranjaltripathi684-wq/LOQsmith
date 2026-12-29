// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Pranjal Tripathi
// Made-up games with covers drawn for this demo. The app shows the logos of your own games, from
// files that are already on your PC.

export const SOURCES = { steam: "Steam", epic: "Epic Games", gog: "GOG", ubisoft: "Ubisoft Connect",
  xbox: "Xbox", riot: "Riot Games", manual: "Added by you" };
export const LAUNCHERS = [["Steam", "S"], ["Epic Games", "EG"], ["GOG Galaxy", "GG"], ["Xbox", "X"]];

const cover = (id, from, to, shapes) => `<svg viewBox="0 0 120 120" aria-hidden="true"><defs>
<linearGradient id="${id}" x2="0" y2="1"><stop stop-color="${from}"/><stop offset="1" stop-color="${to}"/>
</linearGradient></defs><rect width="120" height="120" fill="url(#${id})"/>${shapes}</svg>`;
const petals = [0, 72, 144, 216, 288].map((a) => `<path d="M60 60C44 46 46 22 60 16c14 6 16 30 0 44Z"
 transform="rotate(${a} 60 60)"/>`).join("");
const spokes = [0, 60, 120, 180, 240, 300].map((a) => `<path d="M60 40v14" transform="rotate(${a} 60 60)"/>`).join("");

export const GAMES = [
  { key: "harbour", name: "Harbour Nine", source: "steam", exes: ["harbournine.exe"], fps: 122,
    folder: "D:\\Games\\Steam\\steamapps\\common\\Harbour Nine",
    logo: cover("c1", "#0c1f3f", "#1d4e6b", `<circle cx="88" cy="27" r="9" fill="#f6e7b4"/>
<path d="M44 40 0 22v26Z" fill="#ffe08a" opacity=".55"/><path d="M44 40l76-14v32Z" fill="#ffe08a" opacity=".22"/>
<path d="M38 82l4-36h12l4 36Z" fill="#f4f1ea"/><path d="M40.5 60h15l1 9h-17Z" fill="#e2574c"/>
<path d="M41 46v-9h14v9Z" fill="#ffd45e"/><path d="M39 37l9-9 9 9Z" fill="#e2574c"/>
<path d="M0 82h120v38H0Z" fill="#0a2a3d"/><path d="M8 92h34M54 92h20M88 92h24M20 103h22M58 103h42M6 113h18M40 113h30M90 113h20" stroke="#4aa3b8" stroke-width="2.5" stroke-linecap="round"/>`) },
  { key: "orchid", name: "Orchid Protocol", source: "epic", exes: ["orchidprotocol.exe"], fps: 96,
    folder: "D:\\Games\\Epic\\OrchidProtocol",
    logo: cover("c2", "#2a0f45", "#64205f", `<path d="M60 6l47 27v54l-47 27-47-27V33Z" fill="none" stroke="#ff8fd8" stroke-width="2" opacity=".5"/>
<g fill="#ff79c9" opacity=".92">${petals}</g><circle cx="60" cy="60" r="9" fill="#ffe08a"/><circle cx="60" cy="60" r="3.5" fill="#2a0f45"/>`) },
  { key: "lantern", name: "Lantern Keep", source: "gog", exes: ["lanternkeep.exe"], fps: 141,
    folder: "D:\\Games\\GOG\\Lantern Keep",
    logo: cover("c3", "#3a1d10", "#140a08", `<circle cx="60" cy="66" r="42" fill="#ff9d3c" opacity=".16"/><circle cx="60" cy="66" r="29" fill="#ffb454" opacity=".25"/>
<path d="M50 26a10 10 0 0 1 20 0" fill="none" stroke="#e9c48a" stroke-width="3.5"/><path d="M42 40h36l-5-11H47Z" fill="#e9c48a"/>
<path d="M44 42h32v46H44Z" fill="#5b2c12"/><path d="M48 46h24v38H48Z" fill="#ffcf6e"/><path d="M60 52c9 10 7 26 0 28-7-2-9-18 0-28Z" fill="#fff3cf"/>
<path d="M40 88h40v7H40Z" fill="#e9c48a"/>`) },
  { key: "skyward", name: "Skyward Courier", source: "steam", exes: ["skyward.exe"], fps: 133,
    folder: "D:\\Games\\Steam\\steamapps\\common\\Skyward Courier",
    logo: cover("c4", "#5b8def", "#f7c7a3", `<path d="M0 96c18-14 34-12 48-2 16-14 40-14 72 2v24H0Z" fill="#fff" opacity=".75"/>
<path d="M18 84c22-2 24-26 48-34" fill="none" stroke="#fff" stroke-width="2.5" stroke-dasharray="5 6" stroke-linecap="round"/>
<path d="M104 24 46 52l19 8Z" fill="#fff"/><path d="M104 24 65 60l4 22Z" fill="#dfe8fb"/><path d="M104 24 69 82l12-14Z" fill="#fff"/>`) },
  { key: "rally", name: "Rust and Rally", source: "xbox", exes: ["rustandrally.exe"], fps: 118,
    folder: "D:\\XboxGames\\Rust and Rally",
    logo: cover("c5", "#f2a03d", "#b63b22", `<path d="M0 78h120M0 88h120M0 98h120M0 108h120" stroke="#7d2415" stroke-width="4"/>
<circle cx="60" cy="60" r="34" fill="#241a18"/><circle cx="60" cy="60" r="34" fill="none" stroke="#3d2e2a" stroke-width="5" stroke-dasharray="7 5"/>
<circle cx="60" cy="60" r="20" fill="#d9d2c7"/><g stroke="#241a18" stroke-width="4" stroke-linecap="round">${spokes}</g><circle cx="60" cy="60" r="5" fill="#b63b22"/>`) },
  { key: "dockyard", name: "Tiny Dockyard", source: "manual", exes: ["dockyard.exe"], fps: 144,
    folder: "D:\\Games\\Tiny Dockyard",
    logo: cover("c6", "#bfe8e0", "#3f9c93", `<path d="M32 22h8v66h-8Z" fill="#f2c14e"/><path d="M22 26h76v7H22Z" fill="#f2c14e"/><path d="M36 12 24 28h24Z" fill="#d9a22f"/>
<path d="M84 33v18" stroke="#23494a" stroke-width="2.5"/><path d="M68 51h32v16H68Z" fill="#e2574c"/><path d="M76 51v16M84 51v16M92 51v16" stroke="#b63b36" stroke-width="2"/>
<path d="M54 88h52l-8 16H60Z" fill="#23494a"/><path d="M64 74h14v14H64Z" fill="#4a7fd0"/><path d="M80 74h14v14H80Z" fill="#f4f1ea"/><path d="M0 104h120v16H0Z" fill="#1d6b6b"/><path d="M18 88h36v5H18Z" fill="#8a6b2a"/>`) },
];
export const EXTRA = { key: "moss", name: "Moss Garden", source: "manual", exes: ["mossgarden.exe"], fps: 144,
  folder: "D:\\Games\\Moss Garden",
  logo: cover("c7", "#24432c", "#0f2417", `<circle cx="60" cy="118" r="46" fill="#4f8f4f"/><circle cx="26" cy="124" r="30" fill="#3d7541"/><circle cx="98" cy="124" r="32" fill="#69a65a"/>
<path d="M60 82V48" stroke="#b9e08d" stroke-width="3.5" stroke-linecap="round"/><path d="M60 54c-4-18-20-22-30-20 2 14 14 24 30 20Z" fill="#9fd36c"/><path d="M60 48c2-18 16-26 28-26 0 16-10 28-28 26Z" fill="#c7ec95"/>`) };
