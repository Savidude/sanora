"""Sample tutor messages for the narration listening test.

Each scene is written the way the tutor's translator returns it today: Finnish
with `[[gloss]]` after words and `(help)` after harder ones, sometimes after
the punctuation. `path` is the scene from the episode screenshot, and `note`
comes from the tutor tests; the others were written for this test to cover
dialogue, tension, several speakers and a quiet, sad moment.
"""

SCENES: list[dict[str, str]] = [
    {
        "id": "path",
        "about": "Calm relief, narrator only. Help text after the full stop.",
        "message": (
            "Annat[[you give]] oksan[[the branch]] Carlosille ja yhdessä[[together]] "
            "kiilaatte[[wedge]](wedge) sen[[it]] rakoon[[into the gap]](into the gap) "
            "ja naulaatte[[nail]](nail) sen[[it]] tiukasti[[firmly]]. (firmly) "
            "Polku[[the path]] on nyt[[now]] turvallinen[[safe]] ja auki[[open]]. (open) "
            "Käveletkö[[do you walk]](walk) eteenpäin[[forward]] Lenan ja Carlosin "
            "kanssa[[with]] kohti[[toward]] kartan[[the map's]] X-merkkiä[[X mark]]? "
            "(the X mark)"
        ),
        "message_en": (
            "You hand the branch to Carlos and together you wedge it into the gap and "
            "nail it firmly. The path is now safe and open. Do you walk forward with "
            "Lena and Carlos toward the X mark on the map?"
        ),
    },
    {
        "id": "note",
        "about": "Fear. A threatening note is read out.",
        "message": (
            "Sinä luet[[read]] lapun[[the note]] (the note) kupissa[[on the cup]]. "
            'Siinä[[in it]] lukee[[says]]: "Lähde[[leave]] (leave) nyt[[now]]. Minä '
            'tiedän[[know]], missä[[where]] sinä olet[[are]]." Kätesi[[your hands]] '
            "(your hands) tärisevät[[shake]] (are shaking), kun[[as]] pidät[[you hold]] "
            "paperia[[the paper]]. Menetkö[[do you go]] keittiöön[[to the kitchen]] "
            "(to the kitchen) etsimään[[to find]] (to look for) jotakuta[[someone]] "
            "(someone), joka[[who]] voi[[can]] auttaa[[help]]?"
        ),
        "message_en": (
            'You read the note on the cup. It says: "Leave now. I know where you '
            'are." Your hands shake as you hold the paper. Do you go to the kitchen '
            "to look for someone who can help?"
        ),
    },
    {
        "id": "cafe",
        "about": "Cheerful. Narrator and one young woman.",
        "message": (
            "Astut[[you step]](you step) pieneen[[small]] kahvilaan[[into the café]]. "
            "Tiskin[[the counter]] takana[[behind]] seisoo[[stands]] nuori[[young]] "
            "nainen[[woman]]. Hän hymyilee[[smiles]] ja sanoo[[says]]: "
            '"Huomenta[[good morning]]! Tänään[[today]] meillä on tuoreita[[fresh]]'
            "(fresh) korvapuusteja[[cinnamon buns]](cinnamon buns). Mitä saisi olla"
            '[[what would you like]]?" Tilaatko[[do you order]](do you order) '
            "kahvin[[a coffee]] ja korvapuustin[[a cinnamon bun]]?"
        ),
        "message_en": (
            "You step into a small café. Behind the counter stands a young woman. She "
            'smiles and says: "Good morning! Today we have fresh cinnamon buns. What '
            'would you like?" Do you order a coffee and a cinnamon bun?'
        ),
    },
    {
        "id": "guard",
        "about": "Tension. An angry guard shouts, with a dialogue tag after the quote.",
        "message": (
            "Vartija[[the guard]](the guard) astuu[[steps]] eteesi[[in front of you]]"
            "(in front of you) ja nostaa[[raises]] kätensä[[his hand]]. "
            '"Seis[[stop]]! Tämä[[this]] alue[[area]] on suljettu[[closed]](closed). '
            'Mitä[[what]] sinä teet[[are doing]] täällä[[here]]?" hän '
            "huutaa[[shouts]](shouts). Hänen äänensä[[his voice]](his voice) on "
            "kova[[hard]] ja kylmä[[cold]]. Näytätkö[[do you show]](do you show) "
            "hänelle[[to him]] avaimen[[the key]]?"
        ),
        "message_en": (
            'The guard steps in front of you and raises his hand. "Stop! This area '
            'is closed. What are you doing here?" he shouts. His voice is hard and '
            "cold. Do you show him the key?"
        ),
    },
    {
        "id": "market",
        "about": "Busy and lively. Three speakers: narrator, old seller, small girl.",
        "message": (
            "Torilla[[at the market]] on paljon[[a lot of]] ihmisiä[[people]]. "
            "Vanha[[old]] mies[[man]] myy[[sells]] mansikoita[[strawberries]]"
            '(strawberries). "Tuoreita mansikoita[[fresh strawberries]]! Vain[[only]] '
            'viisi[[five]] euroa[[euros]] litra[[a litre]]!" hän huutaa[[shouts]]. '
            "Pieni[[small]] tyttö[[girl]] vetää[[pulls]] äitiään[[her mother]]"
            '(her mother) hihasta[[by the sleeve]](by the sleeve). "Äiti, '
            "äiti[[mom]], ostetaan[[let's buy]](let's buy) mansikoita[[strawberries]]!\" "
            "Ostatko[[do you buy]] sinäkin[[you too]] litran[[a litre]] "
            "mansikoita[[of strawberries]]?"
        ),
        "message_en": (
            "There are a lot of people at the market. An old man is selling "
            'strawberries. "Fresh strawberries! Only five euros a litre!" he shouts. '
            "A small girl pulls her mother by the sleeve. \"Mom, mom, let's buy "
            'strawberries!" Do you also buy a litre of strawberries?'
        ),
    },
    {
        "id": "grandma",
        "about": "Quiet and sad. An old woman whispers.",
        "message": (
            "Mummo[[grandma]] istuu[[sits]] ikkunan[[the window]] vieressä[[next to]] "
            "ja katsoo[[looks at]] lunta[[the snow]](the snow). Hän ottaa[[takes]] "
            'kätesi[[your hand]] ja kuiskaa[[whispers]](whispers): "Minä olen '
            "niin[[so]] iloinen[[happy]], että[[that]] tulit[[you came]]. Älä[[don't]] "
            'unohda[[forget]](forget) minua[[me]]." Hänen silmänsä[[her eyes]] ovat '
            "märät[[wet]](wet). Halaatko[[do you hug]](do you hug) häntä[[her]]?"
        ),
        "message_en": (
            "Grandma sits by the window and looks at the snow. She takes your hand "
            'and whispers: "I am so happy that you came. Don\'t forget me." Her eyes '
            "are wet. Do you hug her?"
        ),
    },
]
