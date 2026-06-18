# Output Data Structure

## Overview
The question generation pipeline produces three distinct JSON output files, each serving a specific purpose in the quality assurance and content management workflow.

## Output Files

### `questions.json`
Repository of successfully generated questions that meet all quality standards and are ready for use or further processing.

### `quarantined.json`
Storage for questions identified as having potential issues requiring expert human review. This file is part of the hot-loop mechanism for quality control, enabling rapid identification and resolution of problems before release.

### `quarantined-visual.json`
Repository for questions containing visual components that extend beyond plain LaTeX or text formatting. These questions require graphical elements such as diagrams, images, or charts either as question prompts, explanation content, or answer options.

## Data Format
All three JSON files maintain a consistent structure: each file contains a list of dictionaries, where each dictionary represents a single question or problematic entry.
 
->the prompt will be a list of four dictionaries, 
dict at index 0 :- this will be not cheageable forever. 
                   this dict will have 3 items. 
                   item 1 (key=system-information):- this will be a dicionary of 4 items and the first item will have a key called "system discrioption" and it will have a detail information how the system is organised, as a string it will explain in detail how the system(which is a list of 4 dictionaries) is organised and what information is in each  dict, sub-dict and list each and everything will be written so that the llm can understand everything well.dont forget that it will explain clearly the architecture of this list of 4 dictionaries as a whole. and the second item will have a key called "workflow" and it will show us how the multi agent pipe line is, it is a string value telling us ethe system pipeline works as follows "Brainstormer -> Generator -> Answerer -> Polisher". 
                   the other item would be the instruction item which will have the exact the first instruction the llm is going to read. the llm will follow that for its actions and it will have a key name "instruction-prompt"
                   the other item would be the role item which will tell the llm how to act.
                   item 2 (key= universal-rule):- this is a dictionary of rules that will be used for this pipeline, different agents will use specific rules from here to do their job. it will have three items, and all of them will have a nested dictionary ad a value. 
                   A, nested dict 1 :- the first item will have a key "euee_examination_rules" which tells us euee examinations are prepared and what their blue print is, the "brainstorm" and "polish" pipelines actually refer to this dictionary to generate a high quality output. 
                   B. nested dict 2 :-the second item will have a key of."difficulty_calibration_rules" which will have a dictionary as value to with the rules to calibrate the questions how difficulte the questions are from 1-15. the "brainstorm" agent will use this to assign difficulty to the question blueprint ideas it generates.
                   D.nested dict 3 :- and the third item here will have a key "Table of contents for all subject" and it has a value of dictionary which will have a nested dictionary for each subject which is used by the polisher agent to assign a source to each question, the polish agent will see the question and it will also see to which subject it belongs in the other dictionary at the index "1" in the list and it will check this "Table of contents for all subject" key to check to which chapter and sub chapter in that specific subject the question belongs. and the polisher will assign source:"subject_grade_chapter_subchapter" so that it would become easy to understand where that questions was sourced from.
                   item 3 will have a key named "action protocols" and and as a value it will have a nested  dictionary which will have 4 items. this action protocols is a guide line to the llm what to do based on the short  instruciton that will be given int he last index of this list. in the last index of this list of dictionaries as a whole there is a dictionary of only 1 item with a name of an agent as a key. and as a value it will have a nested dictionary of multiple items, the nature and amount of the items inside will depend ont he name of the key, which as i said will have an agent name as a key. so the llm will look at the the last index in this list of dict and it will see the key of the dict which is in the last index and it will straight come in to this field, which is the 3rd item of the dictionary in the 0th index of the list and it will find the key action_protocols and with int hat action protocols dictionary it will find an item in the dictionary with a key the same as the key of the forth dictionary on the list. and after mapping that exact item it will look at the value which is a dictionary and it will read the value under the "instructions" key and under the "expected_output" key. 


dict at index 1 :- this will change when we change from one subject to another subject,
                   and it will change once in p*4 llm-request cycles. when p is the number of blocks in the master-atomic.json for that subject_grade. 
dict at index 2 :- this is target blocks which holds a list of dictionaries in which one dict is a block. this will change once in n*4 llm-request cuycles. when n is the number of blocks in that dictionary. 
dict at index 3:- this will hold the command that tells the llm what to do at that exact time. this will change every llm clock cyle because the we are running an agentic workflow with 4 different agents. 
