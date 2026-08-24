# Task 

We have to work on Rdkit python library  to extract information like 

- original smiles ( We are already doing that)
- Canonical smiles
- Isomeric smiles
- inchi
- inchikey
- ECFP 


RDkit python library -  https://www.rdkit.org/docs/GettingStartedInPython.html


## Workflow 

- We are already extracting Smiles and other info , for each Smile we also need to extract the above mentioned properties using Rdkit.
- We also need a end point - which will accept a smiles string and return the above mentioned properties ,so if SMILES can be edited by the user, we will send the updated smiles string to the end point, and the end point should return the updated properties.

## Instructions

- Do not install or run any package locally . We only run this application in docker . That's why we don't have any local dependencies and virtual environment. 

- It is self explanatory by the existing code . 

- Write the code in a modular way , so that it is easy to understand and maintain. Just like we have done in the existing code.

- First answer me if RDKit can return the above mentioned properties for a given smiles string.


