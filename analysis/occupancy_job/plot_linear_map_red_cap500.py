from pathlib import Path
import ROOT as R
R.gROOT.SetBatch(True);R.gStyle.SetOptStat(0)
p=Path(__file__).resolve().parent;f=R.TFile.Open(str(p/'occupancy.root'));h=f.Get('map').Clone('map_linear_red');h.SetDirectory(0)
cap=500
h.SetTitle('Run 125686: SH edep >0.0005 MeV;Straw within plane (panel #times 96 + straw);Offline plane;Hits')
h.SetMinimum(0);h.SetMaximum(cap);h.GetYaxis().SetNdivisions(36)
c=R.TCanvas('linear_map_red','',1700,1000);c.SetRightMargin(.14);h.Draw('COLZ');boxes=[]
for x in range(1,577):
 for y in range(1,37):
  if h.GetBinContent(x,y)>cap:
   box=R.TBox(h.GetXaxis().GetBinLowEdge(x),h.GetYaxis().GetBinLowEdge(y),h.GetXaxis().GetBinUpEdge(x),h.GetYaxis().GetBinUpEdge(y));box.SetFillColor(R.kRed);box.SetLineColor(R.kRed);box.SetLineWidth(0);box.Draw('same');boxes.append(box)
l=R.TLatex();l.SetNDC();l.SetTextSize(.026);l.SetTextColor(R.kRed);l.DrawLatex(.57,.91,f'Red: >500 hits ({len(boxes)} straws)')
for ext in ['png','pdf']:c.SaveAs(str(p/('straw_occupancy_map_linear_cap500_red.'+ext)))
print('Red bins',len(boxes))
