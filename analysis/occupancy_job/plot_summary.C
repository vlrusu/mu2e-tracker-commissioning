#include <TFile.h>
#include <TTree.h>
#include <TCanvas.h>
#include <TH1D.h>
#include <TH2D.h>
#include <TStyle.h>
#include <fstream>
void plot_summary(){
 gStyle->SetOptStat(0);TFile f("../reconstruction/run125686_ntuple.root");auto t=(TTree*)f.Get("MakeDigiNtuple/digis");
 TH1D all("all","Run 125686: all reconstructed SH;Offline plane;Hits",36,-.5,35.5);
 TH1D cut("cut","Run 125686: SH edep >0.0005 MeV;Offline plane;Hits",36,-.5,35.5);
 TH2D map("map","Run 125686: SH edep >0.0005 MeV;Straw within plane (panel #times 96 + straw);Offline plane;Hits",576,-.5,575.5,36,-.5,35.5);
 t->Draw("((sh.sid>>10)&63)>>all","","goff");
 t->Draw("((sh.sid>>10)&63)>>cut","sh.edep>0.0005","goff");
 t->Draw("((sh.sid>>10)&63):(((sh.sid>>7)&7)*96+(sh.sid&127))>>map","sh.edep>0.0005","goff");
 TCanvas c("summary","",1500,1050);c.Divide(1,2);
 c.cd(1);gPad->SetLogy();gPad->SetGridx();all.SetFillColor(kAzure-9);all.SetMinimum(.5);all.GetXaxis()->SetNdivisions(36);all.Draw("hist");
 c.cd(2);gPad->SetGridx();cut.SetMinimum(0);cut.SetFillColor(kAzure-4);cut.GetXaxis()->SetNdivisions(36);cut.Draw("hist");c.SaveAs("plane_occupancy.png");c.SaveAs("plane_occupancy.pdf");
 TCanvas cm("channels","",1700,1000);cm.SetRightMargin(.14);cm.SetLogz();map.SetMinimum(1);map.GetYaxis()->SetNdivisions(36);map.Draw("COLZ");cm.SaveAs("straw_occupancy_map.png");cm.SaveAs("straw_occupancy_map.pdf");
 std::ofstream csv("plane_counts.csv");csv<<"offline_plane,all_SH,SH_edep_gt_0p0005\n";for(int p=0;p<36;++p)csv<<p<<","<<static_cast<long long>(all.GetBinContent(p+1))<<","<<static_cast<long long>(cut.GetBinContent(p+1))<<"\n";
 TFile o("occupancy.root","RECREATE");all.Write();cut.Write();map.Write();
}
