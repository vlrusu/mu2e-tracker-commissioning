#include <TFile.h>
#include <TTree.h>
#include <fstream>
#include <iostream>
void count_inputs(){std::ifstream in("sources.txt");std::string path;while(std::getline(in,path)){TFile f(path.c_str());auto t=(TTree*)f.Get("Events");if(!t)throw std::runtime_error("Missing Events");std::cout<<"INPUT_EVENTS "<<path<<" "<<t->GetEntries()<<std::endl;}}
