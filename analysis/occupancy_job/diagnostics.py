from pathlib import Path
import ROOT as R,csv,json
R.gROOT.SetBatch(True);R.gStyle.SetOptStat(0)
p=Path(__file__).resolve().parent;f=R.TFile.Open(str(p/'../reconstruction/run125686_ntuple.root'));t=f.Get('MakeDigiNtuple/digis')
a=R.TH1D('allmn','',1000,-.5,999.5);b=R.TH1D('cutmn','',1000,-.5,999.5)
t.Draw('sh.mnid>>allmn','','goff');t.Draw('sh.mnid>>cutmn','sh.edep>0.0005','goff')
with (p/'panel_counts.csv').open('w') as o:
 w=csv.writer(o);w.writerow(['mnid','all_SH','SH_edep_gt_0p0005']);w.writerows((m,int(a.GetBinContent(m+1)),int(b.GetBinContent(m+1))) for m in range(1000) if a.GetBinContent(m+1))
print('raw',int(a.GetEntries()),'cut',int(b.GetEntries()),'raw panels',sum(a.GetBinContent(m+1)>0 for m in range(1000)),'cut >=100',sum(b.GetBinContent(m+1)>=100 for m in range(1000)))
print('selected panels',[(m,int(b.GetBinContent(m+1))) for m in range(1000) if b.GetBinContent(m+1)])
raw=R.TH2D('rawmap','Run 125686: all reconstructed SH, no energy cut;Straw within plane (panel #times 96 + straw);Offline plane;Hits',576,-.5,575.5,36,-.5,35.5)
t.Draw('((sh.sid>>10)&63):(((sh.sid>>7)&7)*96+(sh.sid&127))>>rawmap','','goff')
c=R.TCanvas('rawcan','',1700,1000);c.SetRightMargin(.14);c.SetLogz();raw.SetMinimum(1);raw.GetYaxis().SetNdivisions(36);raw.Draw('COLZ');c.SaveAs(str(p/'straw_occupancy_no_edep_cut.png'))
ct=R.TCanvas('timing','',1500,1100);ct.Divide(1,2);keep=[]
for i,(cut,title) in enumerate([('','All reconstructed SH'),('sh.edep>0.0005','SH edep >0.0005 MeV')]):
 h=R.TH2D('time'+str(i),'Run 125686: '+title+';SH time [#mus];Offline plane;Hits',200,0,200,36,-.5,35.5)
 t.Draw('((sh.sid>>10)&63):sh.time/1000>>time'+str(i),cut,'goff');ct.cd(i+1);R.gPad.SetRightMargin(.14);R.gPad.SetLogz();h.SetMinimum(1);h.GetYaxis().SetNdivisions(36);h.Draw('COLZ');keep.append(h)
for ext in ['png','pdf']:ct.SaveAs(str(p/('hit_time_vs_plane.'+ext)))
