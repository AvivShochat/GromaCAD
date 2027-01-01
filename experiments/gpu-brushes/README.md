# Would a graphics card speed up meshes and sculpting? (2027-01-01)

Short answer: not at today's sizes. It pays off for sculpting much finer than the app allows now.

`brushes.js` has the Clay brush in WebGPU, and as a tight loop on the processor. Both match `plugins/organic/ui/clay.js`
to within 0.001 mm. Nothing in the app uses them. WebGPU was chosen over GPU code in the Python engine because it needs no
driver, download or extra library.

- Speed test for any computer: `python make.py speed-test.html`, then open the page in Chrome or Edge.
- `check.py` runs it without a window; the workflow `gpu-brushes.yml` does that on a Mac with a real (shared) Apple card.

## Brushes: ms for one frame of 4 Clay touches, GitHub's Mac, real Apple graphics card

| Grid, brush on a 170 mm face | Processor, as it is | Processor, tight loop | Card, copied back |
|---|---|---|---|
| 160 x 160 ("Highest"), 20 mm | 3.1 | 4.0 | 2.5 |
| 160 x 160, 50 mm | 11.4 | 7.6 | 4.1 |
| 320 x 320, 50 mm | 51.6 | 34.6 | 4.0 |
| 640 x 640, 50 mm | 173.7 | 92.6 | 11.9 |
| 1280 x 1280, 50 mm | not run | 308 | 38.7 |

16 ms feels smooth. One small touch and back takes 1.8 ms at best, so small work gains nothing.
Finding the point under the brush is not in these times: it runs over all triangles (2 ms at 160, 8 ms at 320 on the cloud
machine) and needs a faster search at finer grids.

## The engine, a 170 mm face sculpted all over (a hard case; 4 runs side by side on a 4 core cloud machine)

| Grid | Laying the grid | Checking the solid | Triangles at 0.1 mm |
|---|---|---|---|
| 64 | 0.2 s | 4.0 s | 10.6 s |
| 160 | 1.9 s | 10.6 s | 46 s |
| 320 | 5.7 s | 10.9 s | 104 s |
| 640 | 19 s | 16 s | 104 s |

None of this can move to a card as it is: it is OpenCASCADE, apart from laying the grid (numpy, could be much faster).
The triangles of a sculpted face could come straight from its grid instead of from the kernel.

## Find faces (develop, bea41a4), cloud machine, no graphics card

| Mesh | Total | Search (numpy) |
|---|---|---|
| z_drive_main_a, 23,308 triangles | 13.2 s | 3.8 s |
| z_joint_lower, 31,724 | 22.1 s | 7.6 s |
| a_drive_frame_lower, 35,520 | 38.3 s | 9.8 s |
| Thread_Test_1, 79,822 | 41.4 s | 22.2 s |

(Voron 2.4 printer parts.) The rest is nearly all the kernel. So a card that made the search free would save 25-35%, and half on
the part with modelled threads. It can't as written: 93-96% of the distance tests are on fewer than 100 points and take
about 0.008 ms each, far less than one trip to a card. On a made-up sculpture of 978,600 triangles the search takes 5.5 s
until it gives up and keeps triangles.
