# Aircraft with a spinning propeller

Strata can keep an aircraft still in the wind and spin only its propeller, about an axis you choose with a mate connector. You get the propeller's thrust, torque and power, and the lift and drag of the airframe on its own.

## 1. Model it

Put the airframe and the propeller in the same Part Studio as **separate parts**, where they sit on the real aircraft (a pusher propeller at the back, a tractor at the nose). Leave a small gap between the propeller and the body.

## 2. Set up the flow

1. Add a **Simulation** tab (**+** → **Create Simulation**), choose **Flow** and keep **Around the part**.
2. Set the flight **Speed** and **Flows toward**: the air comes at the nose, so for an aircraft pointing +Z choose **−Z**.

## 3. Make the propeller spin

1. Open **More settings** and tick **Something spins**.
2. **Spinning part**: choose the propeller.
3. **Spin axis → Pick mate connector**, then click on the propeller:
   - the **round side of the hub**: its own axis,
   - the **round edge of the hub bore** (or the hub's edge): its centre and axis, or
   - the **flat end face of the hub/spinner**: its centre and normal.
   A purple arrow shows the axis. Click ✓.
4. **Speed (rpm)**. Positive rpm turns **counter-clockwise looking from the tip of the purple arrow** (right-hand rule). If the propeller would turn the wrong way, press **Flip** (or use a negative rpm).
5. **Run simulation**.

Strata puts a spinning zone tightly around the propeller only (you can set its radius and length by hand). Inside it the air turns with the blades; everything else, including the airframe, stays still.

## 4. Read the result

- **Thrust**, **Torque**, **Shaft power**, **Efficiency**, **Ct / Cp** — the propeller alone.
- **Airframe lift** and **Airframe drag** — the still parts alone.
- **Net drag**: everything together; negative means the propeller pulls the aircraft forward (it would speed up).

> Tip: this is the standard "frozen rotor" method: the blades are held in one position and the result is an average. It is fast and good for thrust and power. Results near the blades depend a little on where they happen to point.
