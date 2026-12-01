#include <TFile.h>
#include <TTree.h>
#include <TLeaf.h>
#include <TSystem.h>
#include <set>
#include <tuple>
#include <iostream>
void validate(long long expected){TFile f("run125686_ntuple.root");auto t=(TTree*)f.Get("MakeDigiNtuple/digis");if(!t||t->GetEntries()!=expected)gSystem->Exit(1);std::set<std::tuple<int,int,int>> ids;for(long long i=0;i<t->GetEntries();i++){t->GetEntry(i);auto key=std::make_tuple((int)t->GetLeaf("run")->GetValue(),(int)t->GetLeaf("srn")->GetValue(),(int)t->GetLeaf("evn")->GetValue());if(!ids.insert(key).second)gSystem->Exit(2);}std::cout<<"VALIDATED "<<expected<<" events\n";}
