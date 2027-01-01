# Features GromaCAD doesn't have

The **Custom features** button in the Part Design toolbar (the sparkle) holds features that are not built in: ones you or an AI agent made, and a few examples, such as **Airfoil wing** and **Coil spring**. They work like every other feature: a dialog with a live preview, a line in the feature list, and a rebuild whenever something before them changes.

## Ask an AI agent for one

1. Connect an agent (document menu › **Connect an AI agent**).
2. Ask for what you need, for example "add a feature that makes gears".
3. The agent writes the feature. GromaCAD checks it before you get it: it has to build, every input has to change the model, and its build has to be split into steps.
4. Find it under **Custom features**, in this document and in every other one.

## See how the shape is made

Open a custom feature (double-click it in the feature list). Under its inputs is **How it is built**: click a step, such as *Airfoil points* or *Root section*, and the model shows that step. **Finished** shows the result again. **Show the code** opens the script in a tab.

## Write your own

1. Click **Custom features** › **Write a new feature**. A tab opens with a working example.
2. Change the code. It is checked while you type, and errors show their line in red.
3. Click **Use in a Part Design**. Features already made with the script follow the code when you change it.
4. Click **Save for all documents** to keep it in the toolbar everywhere, or **Export** to give it to someone. They add the file with **Custom features** › **Import a feature file**.

The language is described in [Groma Script](#custom-features.language).

## Is it safe?

A script can only make and change shapes in the Part Design it is used in. It can't open files, use the network or start programs, and it is stopped when it runs too long or uses too much memory.
