# Project 

Current work - 

We are building a standalone module - which accepts pdfs/Images and return SMILES using Decimer and Decimer-Segmentation library . 

We will run this entirely in docker , so no need to Install any package or setup any virtual environment. 

Right now we accept a pdf and chunk it down page by page using pdf2image , then use decimer-segmentation and decimer to extract smiles . 

Right now entire code is Written in a single file . 


Your use case - 

We have a project which has documents which can contains molecular structure . That project is written in TypeScript . We are planning to send those documents to this module(this will be running in a docker container and expose a fast API endpoint) and get smiles in return . We will be having a bullmq queue in our typescipt project to send documents for processing to this module  one by one and get SMILES in return . 

We need to optimise this module for this  workflow  - 

1) Right now entire code is written in one file , we need to modularise the code into meaningful files . 
2) Right now we are returning number of structures found , smiles and error in pages if found any . 
3) We need to modify the response -  We need information regarding which page contains which modules (page number along with smiles and other information ) , thier SMILES along with confidence for each smiles  . 

we will return token by token confidence for each smile along with as well as 

Geometric Mean (Standard for Sequence Models) - 
Multiplying token probabilities gives sequence probability, but taking the average in log space avoids underflow issues for long strings:

Arithmetic Mean (Quick Average)

Minimum Token Confidence (Weakest Link) - 
If any token prediction is uncertain (e.g., a questionable ring junction or bond), the whole SMILES might be wrong. 


The web page is for quick testing . 


We need to improve the code structure and qulaity and simplicity and make it robust for real usage in production work so it won't break during processing and if something goes wrong it return proper error rather then stucking in infinite processing loop . Since our typescript project with bull  will consume this , we need to prepare this for usage . 

And also suggest what approch would we better if this is being consumed by another project for best optimization and robust usage . Which approch will be best .