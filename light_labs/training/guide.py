"""The Workouts guide: what the bag and bike terms in a plan mean and what to practice.

`ENTRIES` is the fixed list the planner picks from: a bag round or a bike item names
entries by key (`"guide": ["jab-cross", "slip"]`), `plan.check` refuses a key that is not
here, and the app links each one to its entry on `/guide`. Written for someone who needs
every term defined. `link` is one written article, fetched and read when it was added;
None where no page passed.

Punches are described for an orthodox stance (left foot forward); a southpaw swaps left
and right.
"""

# key: (group, title, text, link or None); link is (label, url)
ENTRIES = {
    "rounds": (
        "Reading a session",
        "Rounds: 6×3 min / 1 min rest",
        (
            "Six rounds of three minutes on the bag, one minute of rest between them. Each "
            "round has a focus (R1, R2, …): work on that one thing for the whole round. Keep "
            "moving for the full round; when the work gets ragged, slow the pace but keep "
            "the focus. During rest, walk and breathe through the nose. A percentage "
            "(60% power) is how hard to hit, not how fast to move. Tick each round as it ends."
        ),
        ("Gymdesk: heavy bag workout routines", "https://gymdesk.com/blog/heavy-bag-workout"),
    ),
    "rpe": (
        "Reading a session",
        "RPE: rate of perceived exertion",
        (
            "Effort from 1 to 10 by feel. 2–3: easy, full sentences, could go for hours. 4–5: "
            "steady, short sentences. 6–7: hard, a few words at a time. 8–9: very hard, "
            "single words. 10: all out. Lifts use RIR instead (reps in reserve): 3 RIR means "
            "stopping with three good reps left."
        ),
        (
            "Cleveland Clinic: RPE scale",
            "https://my.clevelandclinic.org/health/articles/17450-rated-perceived-exertion-rpe-scale",
        ),
    ),
    "stance": (
        "Bag",
        "Stance and guard",
        (
            "Feet shoulder width, left foot forward, right heel raised, toes turned about "
            "45°. Knees soft, weight even. Hands at the cheekbones, elbows in, chin down. "
            "Every punch starts from here and returns here; stand at the range where a "
            "straight arm lands with the knuckles, not closer."
        ),
        ("ExpertBoxing: Boxing Stance 101", "https://expertboxing.com/boxing-stance-101"),
    ),
    "jab": (
        "Bag",
        "Jab (1)",
        (
            "The straight lead-hand punch. Snap it out from the guard, turn the fist over at "
            "the end, bring it back along the same line. The right hand stays at the cheek. "
            "Practice: single jabs, doubles, jab while stepping in, jab to the body by "
            "bending the knees, not the waist."
        ),
        ("ExpertBoxing: How to Throw a Jab", "https://expertboxing.com/how-to-throw-a-jab"),
    ),
    "cross": (
        "Bag",
        "Cross (2)",
        (
            "The straight rear-hand punch. Turn the right hip and shoulder through and pivot "
            "on the ball of the right foot; the arm is the last thing to move. The left hand "
            "comes back to the cheek as the right goes out."
        ),
        ("MyBoxingCoach: The Right Cross", "https://myboxingcoach.com/how-to-throw-a-right-cross"),
    ),
    "jab-cross": (
        "Bag",
        "Jab-cross (1-2)",
        (
            "The jab measures the distance, the cross follows on the same line as the jab "
            "returns. Practice: one clean 1-2, reset the feet, repeat; then 1-1-2 and 1-2 "
            "with a step back out afterward."
        ),
        (
            "FightCamp: The Punch Number System 1-6",
            "https://blog.joinfightcamp.com/training/the-punch-number-system-1-6-explained/",
        ),
    ),
    "hook": (
        "Bag",
        "Lead hook (3)",
        (
            "A bent-arm punch from the side. Elbow level with the fist at about 90°, turn "
            "the left hip and pivot the left foot so the body swings the arm; the arm does "
            "not reach. Short range: step in or throw it after a cross (1-2-3)."
        ),
        (
            "FightCamp: How to Throw a Lead Hook",
            "https://blog.joinfightcamp.com/training/how-to-throw-a-lead-hook-punch/",
        ),
    ),
    "uppercut": (
        "Bag",
        "Uppercut (5, 6)",
        (
            "A short punch upward. Dip a little at the knees and drive up through the legs "
            "and hip, palm facing you, elbow close to the ribs. Do not drop the hand to "
            "wind up. On a heavy bag, aim it at an angle into the bag's lower half."
        ),
        (
            "ExpertBoxing: How to Throw an Uppercut",
            "https://expertboxing.com/how-to-throw-an-uppercut",
        ),
    ),
    "body-shots": (
        "Bag",
        "Body shots",
        (
            "Any punch aimed at rib height. Lower yourself by bending the knees with the "
            "back straight and the chin behind the lead shoulder; do not lean. Practice "
            "going low then high: jab to the body, cross to the head."
        ),
        (
            "ExpertBoxing: The Art of Body Punching",
            "https://expertboxing.com/the-art-of-body-punching",
        ),
    ),
    "combinations": (
        "Bag",
        "Combinations and the numbers",
        (
            "1 jab, 2 cross, 3 lead hook, 4 rear hook, 5 lead uppercut, 6 rear uppercut. "
            "A combination is written as its numbers: 1-2-3 is jab, cross, lead hook. Throw "
            "it as one phrase, return to the guard, move, then throw the next. Start with "
            "1-2, 1-1-2, 1-2-3, 1-2-3-2."
        ),
        (
            "FightCamp: The Punch Number System 1-6",
            "https://blog.joinfightcamp.com/training/the-punch-number-system-1-6-explained/",
        ),
    ),
    "slip": (
        "Bag",
        "Slip",
        (
            "Moving the head just off the line of a straight punch. Bend the knees a little "
            "and rotate the shoulders so the head moves a few inches to one side; eyes stay "
            "on the target, hands stay up. Practice: slip right then throw the cross, slip "
            "left then throw the hook."
        ),
        ("ExpertBoxing: How to Slip Punches", "https://expertboxing.com/how-to-slip-punches"),
    ),
    "roll": (
        "Bag",
        "Roll (bob and weave)",
        (
            "Going under a hook. Bend the knees to drop the head in a U shape under the "
            "imagined punch and come up on the other side, back straight, eyes forward. "
            "Practice: 1-2, roll, 3-2."
        ),
        ("MyBoxingCoach: Bob and Weave", "https://myboxingcoach.com/bob-and-weave-roll-with-em"),
    ),
    "pivot": (
        "Bag",
        "Pivot",
        (
            "Turning on the ball of the lead foot while the rear foot swings around, to "
            "change the angle without stepping away. Practice: throw a combination, pivot a "
            "quarter turn, throw again from the new angle."
        ),
        ("MyBoxingCoach: The Pivot", "https://www.myboxingcoach.com/footwork-the-pivot/"),
    ),
    "footwork": (
        "Bag",
        "Footwork",
        (
            "Step with the foot nearest the direction of travel and drag the other the same "
            "distance, so the stance never narrows or crosses. Practice: circle the bag both "
            "ways, step in with the jab and out after the combination, push the bag and "
            "move as it swings."
        ),
        (
            "ExpertBoxing: 4 Basic Footwork Drills",
            "https://expertboxing.com/basic-boxing-footwork-drills",
        ),
    ),
    "power": (
        "Bag",
        "Power shots",
        (
            "Single hard punches or short combinations at 80–90%, with a reset between "
            "them. Power comes from the legs and hip turning through a relaxed arm that "
            "tightens at contact. Wrists straight, wraps on. Left out when a shoulder, "
            "elbow or wrist is sore."
        ),
        ("ExpertBoxing: How to Punch Harder", "https://expertboxing.com/how-to-punch-harder"),
    ),
    "finisher": (
        "Bag",
        "Conditioning finisher",
        (
            "Fast straight punches for a set time, then a short rest, repeated: 30 s on / "
            "15 s off is 30 seconds of non-stop 1-2s at light power, 15 seconds of rest. "
            "Speed and breathing, not power. Last round of a session only."
        ),
        ("ExpertBoxing: Heavy Bag Drills", "https://expertboxing.com/heavy-bag-drills"),
    ),
    "zone-2": (
        "Bike",
        "Zone 2 (easy aerobic)",
        (
            "The effort you could hold for an hour or more: RPE 3–4, breathing through the "
            "nose is possible, full sentences come out. It builds the aerobic base. If "
            "talking gets choppy, lower the level."
        ),
        (
            "TrainingPeaks: Zone 2 training",
            "https://trainingpeaks.com/blog/zone-2-training-for-endurance-athletes/",
        ),
    ),
    "cadence": (
        "Bike",
        "Cadence (rpm)",
        (
            "Pedal turns per minute, shown on the IC4's console. 80–90 rpm is the usual "
            "range for easy riding: light on the legs, smooth circles. Hold the cadence and "
            "change the level to change the effort."
        ),
        ("Peloton: cycling cadence", "https://www.onepeloton.com/blog/cycling-cadence"),
    ),
    "resistance": (
        "Bike",
        "IC4 level",
        (
            "The IC4's resistance knob, 1–100, shown on the console. Its numbers are not "
            "Peloton's: IC4 25 is about Peloton 50. A level in the plan is a starting "
            "guess; the effort (RPE) decides. Report what a level felt like after a ride so "
            "the next plan can use it."
        ),
        (
            "Lamberts Lately: Peloton resistance on an IC4",
            "https://www.lambertslately.com/how-to-convert-peloton-resistance-schwinn-ic4",
        ),
    ),
    "bike-warm-up": (
        "Bike",
        "Bike warm-up before lifting",
        (
            "Eight easy minutes on the IC4 before the first lift in the cold season: 3 min "
            "at level 3, 3 min at level 5, 2 min at level 7, 80–90 rpm, RPE 2–3. It raises "
            "body temperature and loosens the hips; it should not tire the legs. It is not "
            "one of the week's rides, so do not record it on the Watch. Ramp-up sets for the "
            "first lift come after it."
        ),
        ("Peloton: warm-up exercises", "https://www.onepeloton.com/blog/warm-up-exercises"),
    ),
    "cool-down": (
        "Bike",
        "Cool-down",
        (
            "Three to five minutes of easy pedaling at a low level after the work, until "
            "breathing is back to normal, then off the bike."
        ),
        (
            "Cleveland Clinic: cool-down exercises",
            "https://health.clevelandclinic.org/why-you-shouldnt-skip-cool-down-exercises",
        ),
    ),
}

GROUPS = ("Reading a session", "Bag", "Bike")


def known(key):
    return key in ENTRIES


def title(key):
    return ENTRIES[key][1]


def keys(group=None):
    return [k for k, e in ENTRIES.items() if group is None or e[0] == group]
